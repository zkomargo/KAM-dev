#!/bin/bash
# setup.sh : build the engine and the two kits. Run it as a job; a repeated run reuses what exists. Then run ready.sh.
#   SS9_APP     this application in a checkout            SS9_HOME  folder of the run
#   SS9_INPUTS  all checkpoints through year 250,000, already verified as in reports/external/TRANSFER.md
set -euo pipefail
. ${SS9_RUN:?}/env.sh; umask 077
cd $SS9_APP; say "setup starts on $(uname -n)"
python3 -B formal/build.py solar | tail -3
python3 -B formal/million/producer.py
[ -e $SS9_HOME/engine ] || python3 -B formal/million/pin.py $SS9_HOME/engine
python3 -B million/checkpoints.py $SS9_INPUTS --audit 250000
bundle() { [ -e $SS9_HOME/$1.tar.gz.sha256 ] || python3 -B million/kit/bundle.py $SS9_HOME/engine $2 $SS9_HOME/$1.tar.gz --trial 963250 999750 "${@:3}"
  [ -e $SS9_HOME/$1 ] || { (cd $SS9_HOME && sha256sum -c $1.tar.gz.sha256 && mkdir $1.new && tar -xzf $1.tar.gz -C $1.new && mv $1.new $1); }; }
bundle pilot 150000 --pilot
bundle production 250000 --checkpoints $SS9_INPUTS   # SS9_KIT is production/ss9-million, or wherever this archive is unpacked
say "engine $(sha256sum $SS9_HOME/engine/engine.json | cut -c1-16), both kits unpacked"
