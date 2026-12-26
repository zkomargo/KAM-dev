# Copy to env.sh in the folder SS9_RUN together with the scripts, and adapt every line to the site.
export SS9_HOME=/path/to/run/folder                 # shared, writable: engine, kits, logs
export SS9_APP=$SS9_HOME/KAM-dev/applications/planetary-stability
export SS9_INPUTS=$SS9_HOME/received                # verified checkpoints through 250,000
export SS9_KIT=$SS9_HOME/production/ss9-million
export SS9_LOGS=$SS9_HOME/logs
export SS9_KEEP=                                    # permanent storage for the results, may be empty
export SS9_PACKAGES=/path/to/.lake/packages         # built Mathlib at the revision of formal/lakefile.toml
export SS9_PRELOAD=/path/to/fewmaps.so FEWMAPS_BYTES=400000   # applications/sjsu/conditioning/fewmaps.c, may be empty
export SS9_WORKER_MB=1800                           # memory per worker, node-local scratch in memory included; 1200 measured
export SS9_SBATCH="--account=ACCOUNT"               # options of every job
export SS9_FINISH="--partition=QUEUE --time=1-00:00:00"          # the last step of a milestone; cores and memory are added
export SS9_MILESTONES="50000 100000 250000 500000 750000 1000000"
export SS9_MAX_NODES=32                             # nodes of all running jobs of this user
export SS9_MAX_WHOLE=1 SS9_MAX_PART=44 SS9_MAX_JOBS=15        # whole nodes, cores of shared nodes and jobs of this run
# What the run asks for: KIND QUEUE CORES MEMORY TIME LEAST [JOBS [NODES]], separated by semicolons, each queue once. See job.sh.
export SS9_REQUESTS="node QUEUE 96 0 7-00:00:00 02:00:00 1; part SHAREDQUEUE 16 31000 2-00:00:00 02:00:00"
export SS9_LEAP=                                    # program made by leap/build.sh; empty: the serial generator alone
export SS9_LEAP_THREADS=41 SS9_LEAP_LAYOUT=15,5,3,7 # cores for it and their use, see leap.cpp; they should share one processor
export PATH=/path/to/elan/bin:/path/to/python/bin:/path/to/gcc/bin:/path/to/rust/bin:/usr/bin:/bin
export LEAN_NUM_THREADS=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
unset SLURM_MEM_PER_NODE SLURM_MEM_PER_CPU SLURM_NTASKS SLURM_NPROCS   # a job hands these on to the jobs it submits
say() { echo "$(date '+%m-%d %T') $*" | tee -a $SS9_LOGS/run.log; }
