// leap.cpp : the state sequence of the adaptive SS9 generator on many cores.
//
// It uses the arithmetic, the coefficient recursions and the acceptance test of the generated sources in
// formal/build/million/adaptive. Three teams of threads work on successive steps like an assembly line:
//   orbit      the series of the ten bodies. The next step needs only its sum, so this team goes ahead.
//   gradient   the series of the force gradient and the tests that need no matrix; each thread takes whole steps.
//   matrix     the series of the matrix, the last test, and the new matrix.
// Sums are split over the threads of a team. All of them are exact integer sums modulo 2^128 or 2^192, so their order
// cannot change the result. If a step is rejected, the later ones are dropped, and that step is repeated alone with
// the rules of the serial program. The program writes states only, no reports. Nothing here is trusted: interval.py
// runs the original generator over every interval, and that has to give the same states.
//
//   leap YEARS SAVE_YEARS OUTPUT_DIR START_BIN ORBIT,GRADIENT,ROWS,COLUMNS [CPU,CPU,...]
// ORBIT and GRADIENT are numbers of threads. The matrix has ROWS*COLUMNS threads for as many blocks.
#include "tails.hpp"
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cinttypes>
#include <charconv>
#include <cstring>
#include <memory>
#include <string>
#include <thread>
#include <vector>
#ifdef __linux__
#include <sched.h>
#endif
#ifdef __x86_64__
#include <immintrin.h>
#define RELAX (void)0
#else
#define RELAX asm volatile("yield")
#endif
using namespace ss;
namespace {
constexpr int G=7, W=8;                  // seven groups of eight columns; the last two columns are padding
constexpr int MAXT=64, D=8;              // D: steps in progress
constexpr i64 half=Product::half, offset=Product::offset, threshold=Product::threshold;
static_assert(threshold==i64(1)<<13);
static_assert(K<=G*W);

struct Share{int a,b;};
Share share(int count,int parts,int id){return {count*id/parts,count*(id+1)/parts};}
inline double now(){return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();}
inline u64 await(const std::atomic<u64>& a,u64 tag){u64 v;while(((v=a.load(std::memory_order_acquire))>>1)!=tag)RELAX;return v&1;}

// Barrier of a team that also combines one flag of each thread. A tree; the threads have cores of their own and never sleep.
// The last argument is run by thread 0 when all have arrived; it may change the flag before the others go on.
struct alignas(128) Line{std::atomic<u64> up{0};alignas(128) std::atomic<u64> down{0};};
struct Team{
    static constexpr int FAN=5;
    int size;std::unique_ptr<Line[]> line;
    explicit Team(int n):size(n),line(std::make_unique<Line[]>(n)){}
};
struct Sync{
    Team& team;int id;u64 seq=0;
    template<class F> bool operator()(bool flag,F&& last){
        seq++;auto* line=team.line.get();
        const int first=Team::FAN*id+1,end=std::min(first+Team::FAN,team.size);
        for(int c=first;c<end;c++)flag&=await(line[c].up,seq);
        if(id){line[id].up.store(seq<<1|u64(flag),std::memory_order_release);flag=await(line[(id-1)/Team::FAN].down,seq);}
        else flag=last(flag);
        if(first<end)line[id].down.store(seq<<1|u64(flag),std::memory_order_release);
        return flag;
    }
    bool operator()(bool flag=true){return (*this)(flag,[](bool f){return f;});}
};

struct Frame2{alignas(64) Mat f[K][G*W];};
Path path;Frame2 frame;                  // the present state, at current_step
// The three rows of A that belong to one body, as in Product::Arow. A cell has the high digits of all three for one (k,j).
// The products are those of Product: high digit times high digit in full, and high digit times low digit without its lower half,
// the latter only if the high digit has at least 14 bits. Offsets make all factors positive; they are subtracted at the end.
struct alignas(64) Cell{i64 b[3],wide[3];int at,side[3];};       // |digit|, the same or 0 if it is short, j-N*k, 8 if negative
static_assert(sizeof(Cell)==64);
struct alignas(64) Rows{
    Cell cell[(M+1)*N];int end[M+1];     // cells up to degree k
    i64 all[M+1][3],wide[M+1][3];        // sums of the digits up to degree k
    i64 low[M+1][N][3];
    void init(const Jacobian& m,int body){
        int size=0;i64 p[3]{},w[3]{};
        for(int k=0;k<=me;k++){
            for(int j=0;j<N;j++){
                Cell c{};c.at=j-N*k;bool any=false;
                for(int r=0;r<3;r++){
                    const Mat x=m.A[k][3*body+r][j];CHECK(within(x,32));
                    const i64 a=i64((x+half)>>51),b=std::abs(a);
                    c.b[r]=b;c.wide[r]=b>=threshold?b:0;c.side[r]=a<0?W:0;any|=a!=0;
                    p[r]+=b;w[r]+=c.wide[r];low[k][j][r]=i64(u64(x)<<13)>>13;
                }
                if(any)cell[size++]=c;
            }
            end[k]=size;for(int r=0;r<3;r++){all[k][r]=p[r];wide[k][r]=w[r];}
        }
    }
};
struct Scaled{Mat i[6][M+1],j[6][M+1];}; // J times the masses of the two bodies
struct alignas(128) Slot{                // one step in progress
    Path start,end;
    Nominal orbit;                       // coefficients of the orbit, as in nominal.hpp; of x only what the tests need
    int pe,me;bool cut;                  // degrees; cut: a shorter series was used
    Jacobian gradient;                   // R, H, J for each edge, and A
    Scaled scaled[EDGES];
    Rows A[BODIES];
    Mat an[M+1];
    bool good;                           // the tests without the matrix
    alignas(128) std::atomic<u64> ready; // 2*(step+1) when the gradient is there
};
std::unique_ptr<Slot[]> ring;
// Orders for all teams, and how far they are. Steps are counted from the start of the order.
struct Order{u64 steps;int e;bool shorter,save;} order;
alignas(128) std::atomic<u64> orbits{0};
alignas(128) std::atomic<u64> done{0};
alignas(128) std::atomic<bool> stop{false};
std::atomic<double> idle[2]{};           // seconds that the orbit and the matrix waited for the others

struct alignas(64) Digit{i64 h[2][W],l[2][W];};
struct alignas(64) Column{
    Digit d[M+3][N];                     // digits of y, one group of columns
    alignas(64) Mat y[M+3][N][W];
};
std::unique_ptr<Column[]> column;

struct Heavy{int k,j;i64 limit;};        // a high digit of y with at least 14 bits, and which low digits of A it needs
#ifdef __x86_64__
#define VECTOR __attribute__((target("avx512f,avx512ifma")))
using V=__m512i;
VECTOR inline V load(const i64* p){return _mm512_load_si512(p);}
VECTOR inline V same(i64 x){return _mm512_set1_epi64(x);}
VECTOR inline V hi52(V s,V a,V b){return _mm512_madd52hi_epu64(s,a,b);}
VECTOR inline V lo52(V s,V a,V b){return _mm512_madd52lo_epu64(s,a,b);}
VECTOR inline void keep(u64* p,V x){_mm512_store_si512(p,x);}
#else
#define VECTOR
struct V{u64 v[W];};
constexpr u64 mask52=(u64(1)<<52)-1;
inline V load(const i64* p){V x;std::memcpy(x.v,p,sizeof x);return x;}
inline V same(i64 y){V x;for(auto& a:x.v)a=u64(y);return x;}
inline V hi52(V s,V a,V b){for(int t=0;t<W;t++)s.v[t]+=u64((u128(a.v[t]&mask52)*(b.v[t]&mask52))>>52);return s;}
inline V lo52(V s,V a,V b){for(int t=0;t<W;t++)s.v[t]+=u64(u128(a.v[t]&mask52)*(b.v[t]&mask52))&mask52;return s;}
inline void keep(u64* p,V x){std::memcpy(p,x.v,sizeof x);}
#endif
// Degree n of A*y for three rows and eight columns.
VECTOR __attribute__((noinline)) void sums(const Rows& a,const Column& c,int n,const Heavy* heavy,int nh,Mat (*z)[W]){
    const V zero=same(0);
    V h0=zero,h1=zero,h2=zero,l0=zero,l1=zero,l2=zero,m0=zero,m1=zero,m2=zero;
    const Digit* const base=c.d[n];
    for(const Cell *q=a.cell,*end=q+a.end[n];q<end;q++){
        const Digit& d=base[q->at];const i64 *h=d.h[0],*l=d.l[0];
        const V x0=load(h+q->side[0]),x1=load(h+q->side[1]),x2=load(h+q->side[2]);
        const V b0=same(q->b[0]),b1=same(q->b[1]),b2=same(q->b[2]);
        h0=hi52(h0,x0,b0);l0=lo52(l0,x0,b0);m0=hi52(m0,load(l+q->side[0]),same(q->wide[0]));
        h1=hi52(h1,x1,b1);l1=lo52(l1,x1,b1);m1=hi52(m1,load(l+q->side[1]),same(q->wide[1]));
        h2=hi52(h2,x2,b2);l2=lo52(l2,x2,b2);m2=hi52(m2,load(l+q->side[2]),same(q->wide[2]));
    }
    i64 w[3]={a.wide[n][0],a.wide[n][1],a.wide[n][2]};
    for(int q=0;q<nh;q++){
        const auto [k,j,limit]=heavy[q];
        const i64* low=a.low[n-k][j];const i64* h=c.d[k][j].h[0];
        i64 e[3];for(int r=0;r<3;r++){const i64 b=std::abs(low[r]);e[r]=b>limit?b:0;w[r]+=e[r];}
        m0=hi52(m0,load(h+(low[0]<0?W:0)),same(e[0]));
        m1=hi52(m1,load(h+(low[1]<0?W:0)),same(e[1]));
        m2=hi52(m2,load(h+(low[2]<0?W:0)),same(e[2]));
    }
    alignas(64) u64 hs[3][W],ls[3][W],ms[3][W];
    keep(hs[0],h0);keep(hs[1],h1);keep(hs[2],h2);keep(ls[0],l0);keep(ls[1],l1);keep(ls[2],l2);keep(ms[0],m0);keep(ms[1],m1);keep(ms[2],m2);
    for(int r=0;r<3;r++){
        const i128 offsets=(i128(a.all[n][r])<<51)+w[r];
        for(int t=0;t<W;t++)z[r][t]=((i128(hs[r][t])<<52)+ls[r][t]+i128(ms[r][t])*2-offsets)*64;
    }
}

// Nominal::build. A thread has some edges and some coordinates. In degree n it adds up the forces of its edges and sends
// every thread the parts for the coordinates of that thread. Position n+2 is only needed two degrees later, so nobody waits
// for the slowest thread of the same degree. A message for degree n is read before that for degree n+4 is written.
struct Orbit{
    struct alignas(128) Box{std::atomic<u64> tag{0};Real v[N];};
    static std::unique_ptr<Box[]> force,place;
    int id,T;Sync sync;Share edges,axes;std::vector<int> need;u64 turn=0;
    Real own[P+3][N];
    Orbit(int k,Team& team):id(k),T(team.size),sync{team,k},edges(share(EDGES,T,k)),axes(share(N,T,k)){
        for(int u=0;u<T;u++){
            bool use=false;
            for(int l=edges.a;l<edges.b;l++)for(int i=share(N,T,u).a;i<share(N,T,u).b;i++)
                use|=i/3==edge(l).i||i/3==edge(l).j;
            if(use)need.push_back(u);
        }
    }
    Box& to(int n,int from,int u){return force[((n&3)*T+from)*T+u];}
    Box& at(int n,int u){return place[(n&3)*T+u];}
    u64 tag(int n)const{return turn*128+n;}
    bool collect(Slot& z,int n,int e){                          // all forces of degree n, then position n+2
        Real a[N]{};bool ready=true;
        for(int t=0;t<T;t++)__builtin_prefetch(&to(n,t,id));
        for(int t=0;t<T;t++){auto& b=to(n,t,id);ready&=await(b.tag,tag(n));for(int i=axes.a;i<axes.b;i++)a[i]+=b.v[i-axes.a];}
        auto& out=at(n+2,id);
        for(int i=axes.a;i<axes.b;i++){
            Real x=mul(a[i],z.orbit.invacc[n])>>(2*e);
            CHECK(within(x,1));CHECK(small(times(x,(n+1)*(n+2)*(1<<(2*e)))-a[i],140));
            own[n+2][i]=x;out.v[i-axes.a]=x;
        }
        out.tag.store(tag(n+2)<<1,std::memory_order_release);
        return ready;
    }
    void build(Slot& z,const Path& from,int e,bool shorter){
        auto& o=z.orbit;turn++;pe=P;me=M;
        Real x[N];
        for(int i=axes.a;i<axes.b;i++){
            own[0][i]=from.q[i];CHECK(within(own[0][i],64)&&within(from.v[i],1));
            own[1][i]=from.v[i]>>e;
        }
        int n=0;
        for(;n<=P;n++){
            if(n<2)for(int i=0;i<N;i++)x[i]=n?from.v[i]>>e:from.q[i];
            else for(int u:need){
                auto& b=at(n,u);const Share s=share(N,T,u);await(b.tag,tag(n));
                for(int i=s.a;i<s.b;i++)x[i]=b.v[i-s.a];
            }
            Real acc[N]{},sun[3]{};
            for(int l=edges.a;l<edges.b;l++){
                auto [i,j]=edge(l);auto& a=o.edges[l];
                Real s{};
                for(int c=0;c<3;c++){
                    auto* d=a.d[c];
                    d[n]=j==BODIES?x[3*i+c]:x[3*i+c]-x[3*j+c];
                    a.dd[c].put(n,d[n]);s+=prod<true>(a.dd[c],a.dd[c],n);
                }
                CHECK(within(s,8192));a.s[n]=s;
                if(!n){o.radial(a);a.ss.put(0,{});a.sw.put(0,{});}
                else{
                    CHECK(within(s,16));
                    a.ss.put(n,s);a.sw.put(n,times(s,n));
                    Real b=times(prod(a.ss,a.ww,n,1),2*n)+prod(a.sw,a.ww,n,1);
                    CHECK(within(b,20000000));
                    a.w[n]=-mul(mul(b,o.inv2[n]),a.is);
                    CHECK(within(a.w[n],8));CHECK(small(times(mul(a.s[0],a.w[n]),2*n)+b,136));
                }
                a.ww.put(n,a.w[n]);
                for(int c=0;c<3;c++){
                    Real g=prod(a.dd[c],a.ww,n);
                    if(j==BODIES){acc[3*i+c]-=g;sun[c]+=mul(mass_fraction[i],g);}
                    else{acc[3*i+c]-=mul(mass_fraction[j],g);acc[3*j+c]+=mul(mass_fraction[i],g);}
                }
            }
            if(edges.a<BODIES)for(int i=0;i<N;i++)acc[i]-=sun[i%3];
            bool ready=shorter&&n>=32&&n<P&&n%2==0;
            for(int l=edges.a;ready&&l<edges.b;l++)
                ready=small(o.edges[l].w[n],SELECTOR)&&small(o.edges[l].s[n],SELECTOR-2);
            for(int u=0;u<T;u++){
                auto& b=to(n,id,u);const Share s=share(N,T,u);
                for(int i=s.a;i<s.b;i++)b.v[i-s.a]=acc[i];
                b.tag.store(tag(n)<<1|u64(ready),std::memory_order_release);
            }
            // The series ends at n-1 if all threads found that degree small. Degree n is then not used.
            if(n&&collect(z,n-1,e)){pe=n-1;me=std::clamp((pe*53+99)/100+GUARD_M,17,M);break;}
        }
        if(n>P)CHECK(!collect(z,P,e));
        for(int i=axes.a;i<axes.b;i++){
            Real q=own[0][i],v{};
            for(int k=1;k<=pe+2;k++){q+=own[k][i];v+=times(own[k][i],k*(1<<e));}
            z.end.q[i]=q;z.end.v[i]=v;
            o.x[pe+1][i]=own[pe+1][i];o.x[pe+2][i]=own[pe+2][i];
        }
        if(!id){z.start=from;z.pe=pe;z.me=me;z.cut=pe<P;}
    }
    void run(){
        const Path* from=&path;
        // Thread 0 announces a step when all have finished it, and lets them go on when there is room for the next one.
        auto room=[&](u64 k){
            const double t=now();
            while(k>=done.load(std::memory_order_acquire)+D)if(stop.load(std::memory_order_relaxed))return false;
            idle[0].store(idle[0].load()+now()-t);return !stop.load(std::memory_order_relaxed);
        };
        for(u64 k=0;k<order.steps;k++){
            Slot& z=ring[k%D];build(z,*from,order.e,order.shorter);from=&z.end;
            if(!sync(true,[&](bool){orbits.store(k+1,std::memory_order_release);return k+1<order.steps?room(k+1):true;}))return;
        }
    }
};
std::unique_ptr<Orbit::Box[]> Orbit::force,Orbit::place;

// Jacobian::build: the series of each edge, then the rows of A. Then Bounds::add, as far as it does not need the matrix.
struct Gradient{
    int id,T;
    void build(Slot& z){
        pe=z.pe;me=z.me;
        for(int l=0;l<EDGES;l++){
            auto [i,j]=edge(l);
            const auto& v=z.orbit.edges[l];auto& p=z.gradient.jac[l];auto& q=z.scaled[l];
            Small d[3],s,r,hd[3];
            const Mat inv=narrow(v.is),mi=narrow(mass_fraction[i]),mj=j==BODIES?0:narrow(mass_fraction[j]);
            for(int n=0;n<=me;n++){
                for(int c=0;c<3;c++)d[c].put(n,narrow(v.d[c][n]));
                s.put(n,narrow(v.s[n]));
                Mat w=narrow(v.w[n]),b=w-(n?inner(s,r,n,1):0);
                p.R[n]=mul(b,inv);
                CHECK(within(p.R[n],512));CHECK(small(mul(narrow(v.s[0]),p.R[n])-b,80));
                r.put(n,p.R[n]);
                for(int c=0;c<3;c++){p.H[c][n]=inner(r,d[c],n);CHECK(within(p.H[c][n],256));hd[c].put(n,p.H[c][n]);}
                int ij=0;
                for(int a=0;a<3;a++)for(int c=a;c<3;c++,ij++){
                    Mat y=(a==c?w:0)-3*inner(hd[a],d[c],n);
                    CHECK(within(y,64));p.J[ij][n]=y;q.i[ij][n]=mul(mi,y);q.j[ij][n]=mul(mj,y);
                }
            }
        }
        static constexpr int at[3][3]={{0,1,2},{1,3,4},{2,4,5}};
        std::memset(z.gradient.A,0,sizeof z.gradient.A[0]*(me+1));std::memset(z.an,0,sizeof z.an);
        for(int l=0;l<EDGES;l++){
            auto [i,j]=edge(l);
            for(int a=0;a<3;a++)for(int c=0;c<3;c++){
                const int t=at[a][c];const Mat *J=z.gradient.jac[l].J[t],*zi=z.scaled[l].i[t],*zj=z.scaled[l].j[t];
                for(int n=0;n<=me;n++){
                    auto* A=z.gradient.A[n];
                    if(j==BODIES){A[3*i+a][3*i+c]-=J[n];for(int k=0;k<BODIES;k++)A[3*k+a][3*i+c]-=zi[n];}
                    else{
                        A[3*i+a][3*i+c]-=zj[n];A[3*i+a][3*j+c]+=zj[n];
                        A[3*j+a][3*i+c]+=zi[n];A[3*j+a][3*j+c]-=zi[n];
                    }
                }
            }
        }
        for(int i=0;i<BODIES;i++)z.A[i].init(z.gradient,i);
        for(int n=0;n<=me;n++)for(int i=0;i<N;i++)for(int j=0;j<N;j++)z.an[n]=std::max(z.an[n],ab(z.gradient.A[n][i][j]));
        z.good=test(z);
    }
    static bool test(const Slot& z){
        CHECK(pe>=32&&pe<=P&&me>=17&&me<=M&&me<=pe);
        Majorant data[Bounds::groups]{};
        for(int l=0;l<EDGES;l++){
            data[l==0?0:l<9?1:l<17?2:3].absorb(z.orbit,z.gradient,l);
            const auto& s=z.orbit.edges[l].s;
            Real sn{};for(int k=1;k<=pe;k++)sn+=ab(s[k]);
            if(!(times(sn,4)<times(s[0],3)))return false;
            if(!(whole(l<BODIES?76:16)<times(s[0]-sn,1000)))return false;
        }
        for(int g=0;g<Bounds::groups;g++){
            Record v;data[g].assess(v);
            const bool star=g<2;
            auto state=[&]{return small(v.s,132)&&small(v.w,star?128:119)&&small(v.g,star?128:119);};
            if(!(state()&&small(v.r,star?69:60)&&small(v.wd,star?69:60)&&small(v.h,star?77:68)&&small(v.j,star?69:60)))return false;
            if(pe<P){v.s+=v.s;v.w+=v.w;v.g+=v.g;if(!state())return false;}
        }
        return true;
    }
    void run(){
        for(u64 k=id;k<order.steps;k+=T){
            while(orbits.load(std::memory_order_acquire)<=k)if(stop.load(std::memory_order_relaxed))return;
            Slot& z=ring[k%D];build(z);z.ready.store(2*(k+1),std::memory_order_release);
        }
    }
};

void checkpoint(const Path& p,u64 step);
// Tangent::build. A degree needs the digits of all rows, but only of the thread's own columns. Which small products are left
// out depends on the largest digit of a row in all columns, so every thread tells the others the bit lengths in its block.
struct Matrix{
    struct alignas(128) Post{std::atomic<u64> tag{0};unsigned char bits[N];};
    struct Largest{alignas(128) Mat y[M+3];};
    static std::unique_ptr<Post[]> post;static std::unique_ptr<Largest[]> largest;
    int id,R,C;Sync sync;Share rows,cols;u64 turn=0;
    Heavy heavy[(M+1)*N];int nh=0;
    static Share part(int R,int q){const Share s=share(BODIES,R,q);return {3*s.a,3*s.b};}
    Matrix(int k,int r,int c,Team& team):id(k),R(r),C(c),sync{team,k},rows(part(r,k/c)),cols(share(G,c,k%c)){}
    u64 tag(int n)const{return turn*64+n;}
    void put(int n){                                            // digits of degree n, Product::Yrow::from
        auto& p=post[id*(M+3)+n];
        for(int i=rows.a;i<rows.b;i++){
            i64 top=0;
            for(int g=cols.a;g<cols.b;g++){
                auto& c=column[g];auto& d=c.d[n][i];
                for(int t=0;t<W;t++){
                    const Mat x=c.y[n][i][t];CHECK(within(x,16));
                    const i64 a=i64((x+half)>>51),b=i64(u64(x)<<13)>>13;
                    top|=std::abs(a);d.h[0][t]=offset+a;d.h[1][t]=offset-a;d.l[0][t]=offset+b;d.l[1][t]=offset-b;
                }
            }
            p.bits[i-rows.a]=top?64-__builtin_clzll(u64(top)):0;
        }
        p.tag.store(tag(n)<<1,std::memory_order_release);
    }
    void build(Slot& z,int e){
        pe=z.pe;me=z.me;nh=0;turn++;
        Mat yn[M+3]{};
        for(int g=cols.a;g<cols.b;g++)for(int i=rows.a;i<rows.b;i++)for(int t=0;t<W;t++){
            column[g].y[0][i][t]=frame.f[i][g*W+t];column[g].y[1][i][t]=frame.f[N+i][g*W+t]>>e;
        }
        put(0);put(1);
        for(int n=0;n<=me;n++){
            unsigned char bits[N]{};
            for(int t=0;t<R*C;t++)__builtin_prefetch(&post[t*(M+3)+n]);
            for(int t=0;t<R*C;t++){
                const auto& p=post[t*(M+3)+n];const Share s=part(R,t/C);await(p.tag,tag(n));
                for(int j=s.a;j<s.b;j++)bits[j]=std::max(bits[j],p.bits[j-s.a]);
            }
            for(int j=0;j<N;j++)if(bits[j]>=14)heavy[nh++]={n,j,i64(1)<<(63-bits[j])};
            const Mat inv=narrow(z.orbit.invacc[n]);
            for(int i=rows.a;i<rows.b;i+=3)for(int g=cols.a;g<cols.b;g++){
                Mat s[3][W];sums(z.A[i/3],column[g],n,heavy,nh,s);
                for(int r=0;r<3;r++)for(int t=0;t<W;t++){
                    if(g*W+t>=K){column[g].y[n+2][i+r][t]=0;continue;}
                    CHECK(within(s[r][t],2000000));
                    const Mat a=mul(s[r][t],inv)>>(2*e);
                    CHECK(within(a,16));CHECK(small(a*((n+1)*(n+2)*(1<<(2*e)))-s[r][t],79));
                    column[g].y[n+2][i+r][t]=a;
                }
            }
            if(n+2<=me)put(n+2);
        }
        for(int n=0;n<=me+2;n++)for(int g=cols.a;g<cols.b;g++)for(int i=rows.a;i<rows.b;i++)for(int t=0;t<W;t++)
            yn[n]=std::max(yn[n],ab(column[g].y[n][i][t]));
        std::memcpy(largest[id].y,yn,sizeof yn);
    }
    bool test(const Slot& z)const{                              // the rest of Bounds::add
        Mat yn[M+3]{},ys=0,as=0;
        for(int t=0;t<R*C;t++)for(int n=0;n<=me+2;n++)yn[n]=std::max(yn[n],largest[t].y[n]);
        for(int n=0;n<=me+2;n++){ys+=yn[n];if(n<=me)as+=z.an[n];}
        Mat t=tail(z.an,yn,me);
        bool ok=small(t,65)&&ys<8*U&&as<64*U;
        if(me<M){t+=t;ok=ok&&small(t,65);}
        return ok;
    }
    void run(u64 save){
        const int e=order.e;
        for(u64 k=0;k<order.steps;k++){
            Slot& z=ring[k%D];
            const double t=now();
            while(z.ready.load(std::memory_order_acquire)!=2*(k+1))RELAX;
            if(!id)idle[1].store(idle[1].load()+now()-t);
            if(z.good)build(z,e);
            const bool keep=order.save&&(current_step+k+1)%save==0;
            const bool ok=sync(z.good,[&](bool f){
                f=f&&test(z);
                if(!f)stop.store(true);
                else if(!keep)done.store(k+1,std::memory_order_release);
                return f;
            });
            if(!ok)return;
            for(int g=cols.a;g<cols.b;g++)for(int i=rows.a;i<rows.b;i++)for(int w=0;w<W;w++){
                const auto& c=column[g];
                Mat q=c.y[0][i][w],v=0;
                for(int n=1;n<=me+2;n++){q+=c.y[n][i][w];v+=c.y[n][i][w]*(n*(1<<e));}
                frame.f[i][g*W+w]=q;frame.f[N+i][g*W+w]=v;
            }
            if(keep)sync(true,[&](bool f){checkpoint(z.end,current_step+k+1);done.store(k+1,std::memory_order_release);return f;});
        }
    }
};
std::unique_ptr<Matrix::Post[]> Matrix::post;
std::unique_ptr<Matrix::Largest[]> Matrix::largest;

std::string folder;
u64 save_steps,rejected=0,halves=0;double since;
void readback(const char* name){
    auto* f=std::fopen(name,"rb");CHECK(f);
    u64 info[2];CHECK(std::fread(info,8,2,f)==2&&info[0]==0x3130395353ULL);
    current_step=info[1];CHECK(current_step%STEPS==0&&current_step<=1280000000ULL);
    for(auto* p:{&path.q,&path.v})for(auto& z:*p)CHECK(std::fread(&z.lo,16,1,f)==1&&std::fread(&z.hi,8,1,f)==1);
    for(auto& row:frame.f)for(int j=0;j<G*W;j++){row[j]=0;if(j<K)CHECK(std::fread(&row[j],16,1,f)==1);}
    CHECK(std::fgetc(f)==EOF&&!std::ferror(f));CHECK(!std::fclose(f));
}
void checkpoint(const Path& p,u64 step){
    std::string name=folder+"/t"+std::to_string(step/STEPS)+".bin",tmp=name+".partial";
    auto* f=std::fopen(tmp.c_str(),"wb");CHECK(f);
    u64 info[2]={0x3130395353ULL,step};CHECK(std::fwrite(info,8,2,f)==2);
    for(auto* a:{&p.q,&p.v})for(auto& z:*a)CHECK(std::fwrite(&z.lo,16,1,f)==1&&std::fwrite(&z.hi,8,1,f)==1);
    for(auto& row:frame.f)CHECK(std::fwrite(row,16,K,f)==K);
    CHECK(!std::ferror(f)&&!std::fclose(f));CHECK(!std::rename(tmp.c_str(),name.c_str()));
    const double u=now(),ms=1000/double(save_steps);
    std::printf("%" PRIu64 " %.2f s %.4f ms/step | orbit waits %.4f matrix waits %.4f | rejected %" PRIu64 " half steps %" PRIu64 "\n",
                step/STEPS,u-since,(u-since)*ms,idle[0].load()*ms,idle[1].load()*ms,rejected,halves);
    std::fflush(stdout);since=u;idle[0].store(0);idle[1].store(0);
}
u64 parse(const char* s){
    u64 v;auto end=s+std::strlen(s);auto r=std::from_chars(s,end,v);
    CHECK(r.ec==std::errc{}&&r.ptr==end);return v;
}
std::vector<int> list(char* s){
    std::vector<int> v;
    for(char* p=std::strtok(s,",");p;p=std::strtok(nullptr,","))v.push_back(int(parse(p)));
    return v;
}
}
int main(int argc,char** argv){
    if(argc!=6&&argc!=7){std::fprintf(stderr,"Usage: leap YEARS SAVE_YEARS OUTPUT_DIR START_BIN ORBIT,GRADIENT,ROWS,COLUMNS [CPU,CPU,...]\n");return 2;}
#ifdef __x86_64__
    if(!__builtin_cpu_supports("avx512f")||!__builtin_cpu_supports("avx512ifma")){std::fprintf(stderr,"this program needs AVX-512 IFMA\n");return 2;}
#endif
    const u64 years=parse(argv[1]),save=parse(argv[2]);folder=argv[3];
    readback(argv[4]);
    const auto t=list(argv[5]);CHECK(t.size()==4);
    const int To=t[0],Tg=t[1],R=t[2],C=t[3],T=To+Tg+R*C;
    CHECK(To>=1&&To<=N&&Tg>=1&&Tg<=D&&R>=1&&R<=BODIES&&C>=1&&C<=G&&T<=MAXT&&years>0&&save>0&&years%save==0);
    const auto cpu=argc==7?list(argv[6]):std::vector<int>{};CHECK(cpu.empty()||int(cpu.size())>=T);
    const u64 finish=current_step+years*STEPS;CHECK(finish<=1280000000ULL);
    save_steps=save*STEPS;
    ring=std::make_unique<Slot[]>(D);column=std::make_unique<Column[]>(G);
    Orbit::force=std::make_unique<Orbit::Box[]>(4*To*To);Orbit::place=std::make_unique<Orbit::Box[]>(4*To);
    Matrix::post=std::make_unique<Matrix::Post[]>(R*C*(M+3));Matrix::largest=std::make_unique<Matrix::Largest[]>(R*C);
    Team all(T),first(To),last(R*C);
    auto body=[&](int id){
#ifdef __linux__
        if(!cpu.empty()){cpu_set_t s;CPU_ZERO(&s);CPU_SET(cpu[id],&s);CHECK(!sched_setaffinity(0,sizeof s,&s));}
#endif
        Sync sync{all,id};
        std::unique_ptr<Orbit> orbit;std::unique_ptr<Gradient> gradient;std::unique_ptr<Matrix> matrix;
        if(id<To)orbit=std::make_unique<Orbit>(id,first);
        else if(id<To+Tg)gradient=std::make_unique<Gradient>(Gradient{id-To,Tg});
        else matrix=std::make_unique<Matrix>(id-To-Tg,R,C,last);
        auto work=[&]{                                         // carry out the present order; false: no more
            sync();
            if(!order.steps)return false;
            if(orbit)orbit->run();
            if(gradient)gradient->run();
            if(matrix)matrix->run(save_steps);
            sync();return true;
        };
        if(id){
            for(;;)if(!work())return;
        }
        auto give=[&](u64 steps,int e,bool shorter,bool keep){ // returns the number of accepted steps
            order={steps,e,shorter,keep};orbits=0;done=0;stop=false;for(int k=0;k<D;k++)ring[k].ready=0;
            work();const u64 n=done;
            if(steps)path=n==steps?ring[(n-1)%D].end:ring[n%D].start;
            return n;
        };
        since=now();
        while(current_step<finish){
            const u64 n=give(finish-current_step,2,true,true);
            current_step+=n;
            if(current_step==finish)break;
            // Step n was rejected. As in the serial program: the full series if a shorter one was used, then two half steps.
            rejected++;
            auto alone=[&](int e,bool first_try){
                if(first_try){if(give(1,e,true,false))return true;}
                return ring[0].cut&&give(1,e,false,false);
            };
            ring[0].cut=ring[n%D].cut;
            if(!alone(2,false)){CHECK(alone(3,true));CHECK(alone(3,true));halves+=2;}
            current_step++;
            if(current_step%save_steps==0)checkpoint(path,current_step);
        }
        give(0,0,false,false);
    };
    std::vector<std::thread> team;
    for(int k=1;k<T;k++)team.emplace_back(body,k);
    body(0);for(auto& h:team)h.join();
}
