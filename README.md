# SteamRatesEdmWorkflow: HLT and L1 rates for CMS STEAM

`steamrates` measures trigger rates from trigger ntuples: rates and pure rates of HLT paths and L1
seeds, rates of datasets and streams, totals per category (standard, parking, scouting, ...), and
overlap matrices. Results are JSON (for a future comparison website) and CSV (for spreadsheets),
plus a set of figures.

- **Inputs:** EDM ntuples with the `TriggerResults` of a re-run HLT menu (the classic STEAM ntuples;
  `steamrates` can produce them from RAW), NanoAOD with trigger bits (PromptReco data, MC), and the
  first Phase-2 trigger ntuples.
- **Data and MC** go through the same pipeline; only the normalization differs.
- **One config file and one work directory per measurement.** Jobs run locally or on HTCondor.

The old scripts (`Prod/`, `Rates/`, `STEAM_maps/`) are kept in [legacy/](legacy/README.md) for
comparisons.

Contents: [Setup](#setup) · [Quick start](#quick-start-rates-from-existing-ntuples) ·
[Full workflow, step by step](#full-workflow-step-by-step-re-run-a-menu-on-data) ·
[Phase-2 MC](#phase-2-mc-produce-trigger-ntuples-and-measure-rates) ·
[Documentation](#documentation) · [Repository layout](#repository-layout) · [ToDo](#todo)

## Setup

On lxplus (or any machine with CVMFS and EOS):

```bash
cmsrel CMSSW_16_0_6_patch1          # the release that matches your HLT menu (needed for the ntuple production)
cd CMSSW_16_0_6_patch1/src
cmsenv
git clone -b phase2_v2 https://github.com/kelmorab/SteamRatesEdmWorkflow.git   # until it is merged into cms-steam
cd SteamRatesEdmWorkflow
./steamrates --help                 # lists the commands
```

For Phase-2 studies use the Phase-2 release of your menu instead (for example `CMSSW_20_1_0_pre6`,
see [Phase-2 MC](#phase-2-mc-produce-trigger-ntuples-and-measure-rates)). No `scram b` is needed (pure Python). Every command runs inside `cmsenv`, from the repository root:
`./steamrates <command> [options]`, and `./steamrates <command> --help` lists its options. The
counting itself needs only uproot, awkward, numpy and scipy from the CMSSW Python, no PyROOT/FWLite.

## Quick start: rates from existing ntuples

The sample catalog (`sample_catalog/`) lists the central inputs. Each measurement gets its own work
directory (put it on EOS for HTCondor jobs):

```bash
./steamrates catalog list                                                 # RAW inputs and ntuples
./steamrates run configs/rates_403663_PromptNano.yaml -w /eos/user/<l>/<user>/steamrates/rates_403663_PromptNano
./steamrates plots /eos/user/<l>/<user>/steamrates/rates_403663_PromptNano --path HLT_IsoMu24
```

This counts the HLTPhysics PromptReco NanoAOD of run 403663 (1M events, about a minute), merges the
results into `<workdir>/results/` and writes figures to `<workdir>/plots/index.html`. `run` prints
a summary: totals, checks and the top paths.

## Full workflow, step by step: re-run a menu on data

The classic STEAM measurement: re-run an HLT menu on EphemeralHLTPhysics RAW data, count the
results and normalize them to the luminosity of the run. Example: GRun V63 on run 403663
(EphemeralHLTPhysics0-7, lumi sections 400-1700).

**0. Grid proxy.** The production jobs read RAW files via xrootd, and `prepare` asks DAS for the
file list. Put the proxy where the batch nodes can read it:

```bash
voms-proxy-init --voms cms --valid 192:00 --out /afs/cern.ch/user/<l>/<user>/private/x509up
export X509_USER_PROXY=/afs/cern.ch/user/<l>/<user>/private/x509up
```

**1. Choose the RAW input** from the catalog. Its entry has the datasets, the lumi JSON and
everything the normalization needs (sample prescale, number of datasets, average luminosity):

```bash
./steamrates catalog show Run2026D_403663_EphemeralHLTPhysics
```

**2. Make the HLT configuration** with `hltGetConfiguration`. You choose the menu, the process
name (not `HLT`), the HLT prescale column and the global tag; customisations go through
`--customise module.function`. Without `/V<n>` you get the latest version of the menu. Keep `hlt.py`
next to your measurement config, outside the repository:

```bash
mkdir -p ~/steamrates_measurements/403663_V63 && cd ~/steamrates_measurements/403663_V63
hltGetConfiguration /dev/CMSSW_16_0_0/GRun/V63 --full --offline --no-output --data --process MYHLT \
    --type GRun --prescale 2p0E34+ZeroBias+HLTPhysics --globaltag 160X_dataRun3_HLT_v1 --max-events -1 > hlt.py
```

**3. Write the measurement config** (`rates_403663_V63.yaml`, same folder). Relative paths are
relative to the config file. [configs/reference.yaml](configs/reference.yaml) lists every key with
its default:

```yaml
name: rates_403663_V63
input:
  produce:                                   # produce the ntuples first
    raw: Run2026D_403663_EphemeralHLTPhysics
    hlt_config: hlt.py
    output: /eos/user/<l>/<user>/steamrates/ntuples/rates_403663_V63   # hlt_<job>.root go here
batch:
  proxy: /afs/cern.ch/user/<l>/<user>/private/x509up
```

**4. Prepare the work dir.** This gets the RAW file list from DAS (one query per dataset and run), keeps the
files with lumi sections in the lumi JSON, builds the cmsRun config of the jobs from `hlt.py`, and
writes one production job per RAW file (here 3534; this takes a few minutes on EOS):

```bash
cd <path to>/SteamRatesEdmWorkflow
WD=/eos/user/<l>/<user>/steamrates/work/rates_403663_V63
./steamrates prepare ~/steamrates_measurements/403663_V63/rates_403663_V63.yaml -w $WD
```

**5. Test one job** on a few events, locally. It checks the config and prints the wall time, CPU
time and peak memory (the output goes to `$WD/prod/test/`; with 100 events the cmsRun start-up
dominates the time):

```bash
./steamrates testjob $WD --events 100
```

**6. Run the production on HTCondor** and follow it. Work dirs on EOS use the eossubmit schedds
automatically. A job takes 25-55 min and up to ~3 GB per RAW file (default flavour `longlunch`).
Locally, `submit --local` runs at most 5 production jobs (choose them with `--jobs`):

```bash
./steamrates submit $WD --condor
./steamrates status $WD            # done, queued, running, held, failed (with the end of the log), missing
./steamrates submit $WD --condor   # again later: resubmits only the jobs that are not done (failed, held, missing)
```

**7. Count.** When every production job is done, `prepare` sets up the counting stage: it lists the
ntuples and the *complete* lumi sections (all their RAW files processed in every dataset), so the
normalization stays right. Counting is fast, so run it locally (~3 min for 13.5M events) or with
`--condor`. If some production jobs cannot be recovered, `prepare --allow-incomplete` counts the
done ones and leaves the affected lumi sections out.

```bash
./steamrates prepare ~/steamrates_measurements/403663_V63/rates_403663_V63.yaml -w $WD
./steamrates submit $WD --local -j 8
```

**8. Merge and plot:**

```bash
./steamrates merge $WD             # -> $WD/results/  (JSON + CSV, summary printed)
./steamrates plots $WD --path HLT_IsoMu24 --path HLT_Mu50    # -> $WD/plots/index.html
```

**Shortcut:** `./steamrates run <config> -w $WD --condor` does steps 4, 6, 7 and 8 in one go and
waits for the jobs. You can stop it with Ctrl-C (the jobs keep running) and start it again later.

**9. Reuse.** `$WD/prod/catalog_entry.yaml` describes the produced ntuples as a catalog entry. Copy
it into a catalog file under `ntuples:` (your own, or a PR to `sample_catalog/`), and other
measurements can count the same ntuples with `input: {ntuples: <ID>}`. To change only merge
settings (exclusions, overlaps, target luminosity, ...), edit the config and run
`./steamrates run <config> -w $WD --force`: the counting jobs are kept and only the merge runs
again.

**Other inputs.** Your own ntuples: `input: {ntuples: {raw: <catalog RAW ID>, inputs: [...]}}`
(see `configs/reference.yaml`). MC: catalog entries with a cross section or a number of colliding
bunches (example: `configs/rates_Phase2_TTbar.yaml`).

### What you get

`<workdir>/results/`:

| File | Content |
|---|---|
| `summary.json` | input, normalization, totals (input, standard, parking, scouting, ...), checks, warnings |
| `paths_hlt.json/.csv`, `paths_l1.json/.csv` | rate, pure rate, error, category, datasets, prescale per path / L1 seed |
| `datasets.json/.csv`, `streams.json/.csv` | datasets and streams (split ones like EGamma0-5 combined), with pure rates |
| `datasets_split.json/.csv`, `streams_split.json/.csv` | what each split dataset / stream writes |
| `overlaps_*.json` | overlap matrices: datasets, streams, paths, paths × datasets, L1 × datasets/streams, L1 × L1, paths × L1 |
| `excluded_paths.json`, `paths_without_dataset.json` | lists to review |

Definitions (categories, pure-rate references, split datasets, excluded paths) are in
[docs/WORKFLOW.md](docs/WORKFLOW.md#8-merge-from-partial-results-to-rates).

## Full workflow for Phase-2: produce NanoAOD and measure rates on MC

Phase-2 rates are estimated from the following MC samples: QCD in pT bins, W+jets, Drell-Yan. The L1 and HLT menu under study are re-run starring from the fall26 MC sample campaign (GEN-SIM-DIGI-RAW files) to produce NanoAOD skims where only the trigger bits are kept. Each sample is then normalized with its cross section to the target luminosity (7.5e34 = ultimate HL-LHC).

The example uses the `Phase2Fall26DIGI` samples reprocessed with `CMSSW_20_1_0_pre6`. The Phase-2 HLT menu (`HLT:@relvalRun4`) and the latest L1 menu (`v0p0_2026`) are used.

### 0. Grid proxy
Prepare a proxy certificate readable by the batch nodes (the jobs read the RAW files via xrootd, and the file lists come from DAS):

```bash
voms-proxy-init --voms cms --valid 192:00 --out /afs/cern.ch/user/<l>/<user>/private/x509up
export X509_USER_PROXY=/afs/cern.ch/user/<l>/<user>/private/x509up
```

### 1. CMSSW area with the latest L1+HLT menu.
Install the CMSSW area with the latest developments you want to test (skip `git cms-rebase-topic` if you want the clean CMSSW environment):

```bash
mkdir -p $BASE && cd $BASE
cmsrel CMSSW_20_1_0_pre6
cd CMSSW_20_1_0_pre6/src && cmsenv
git cms-init
git cms-rebase-topic <github-user>:<branch>
scram b -j 8
```

### 2. File lists of the samples
Define the list of samples from DAS, one text file per sample with one RAW file per line (one production job per line):

```bash
dasgoclient --query="file dataset=/QCD_Pt-15to20_EMEnriched_TuneCP5_14TeV_pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1-v2/GEN-SIM-DIGI-RAW" &> QCD_Pt-15to20_EMEnriched_TuneCP5_14TeV_pythia8.txt
dasgoclient --query="file dataset=/QCD_Pt-20To30_TuneCP5_14TeV-pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1-v1/GEN-SIM-DIGI-RAW" &> QCD_Pt-20To30_TuneCP5_14TeV-pythia8.txt
dasgoclient --query="file dataset=/QCD_Pt-30To50_TuneCP5_14TeV-pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1-v1/GEN-SIM-DIGI-RAW" &> QCD_Pt-30To50_TuneCP5_14TeV-pythia8.txt
dasgoclient --query="file dataset=/QCD_Pt-50To80_TuneCP5_14TeV-pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1-v1/GEN-SIM-DIGI-RAW" &> QCD_Pt-50To80_TuneCP5_14TeV-pythia8.txt
dasgoclient --query="file dataset=/QCD_Pt-80To120_TuneCP5_14TeV-pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1-v1/GEN-SIM-DIGI-RAW" &> QCD_Pt-80To120_TuneCP5_14TeV-pythia8.txt
dasgoclient --query="file dataset=/QCD_Pt-120To170_TuneCP5_14TeV-pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1-v1/GEN-SIM-DIGI-RAW" &> QCD_Pt-120To170_TuneCP5_14TeV-pythia8.txt
dasgoclient --query="file dataset=/QCD_Pt-170To300_TuneCP5_14TeV-pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1-v1/GEN-SIM-DIGI-RAW" &> QCD_Pt-170To300_TuneCP5_14TeV-pythia8.txt
dasgoclient --query="file dataset=/QCD_Pt-300To470_TuneCP5_14TeV-pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1-v1/GEN-SIM-DIGI-RAW" &> QCD_Pt-300To470_TuneCP5_14TeV-pythia8.txt
dasgoclient --query="file dataset=/QCD_Pt-470To600_TuneCP5_14TeV-pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1-v1/GEN-SIM-DIGI-RAW" &> QCD_Pt-470To600_TuneCP5_14TeV-pythia8.txt
dasgoclient --query="file dataset=/QCD_Pt-600ToInf_TuneCP5_14TeV-pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1-v1/GEN-SIM-DIGI-RAW" &> QCD_Pt-600ToInf_TuneCP5_14TeV-pythia8.txt
dasgoclient --query="file dataset=/WJetsToLNu_TuneCP5_14TeV-amcatnloFXFX-pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1-v3/GEN-SIM-DIGI-RAW" &> WJetsToLNu_TuneCP5_14TeV-amcatnloFXFX-pythia8.txt
dasgoclient --query="file dataset=/DYToLL_M-10To50_TuneCP5_14TeV-pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1-v1/GEN-SIM-DIGI-RAW" &> DYToLL_M-10To50_TuneCP5_14TeV-pythia8.txt
dasgoclient --query="file dataset=/DYToLL_M-50_TuneCP5_14TeV-pythia8/Phase2Fall26DIGI-PU200_200X_mcRun4_realistic_v1_ext1-v1/GEN-SIM-DIGI-RAW" &> DYToLL_M-50_TuneCP5_14TeV-pythia8.txt
```

### 3. Pack the CMSSW area
Pack the CMSSW folder and put the tarball on EOS, where the jobs fetch it:

```bash
cd $BASE
tar -czf Prod_CMSSW_20_1_0_pre6.tgz CMSSW_20_1_0_pre6
mkdir -p $OUT/CondorConfig
cp Prod_CMSSW_20_1_0_pre6.tgz $OUT/CondorConfig/
```

Make a new tarball (with a new name) whenever the menu changes.

### 4. Prepare `$BASE/production/submit.sh`
The job script processes the RAW file on line `<job index> + 1` of the file list and names the output after that file (`<uuid>.root`). Take the script below: 

```bash
#!/bin/bash
# Arguments: <job index> <file list> <output xrootd URL> <tarball>
set -e
JOB=$1; FILELIST=$2; OUTPUT=$3; TARBALL=$4
export SCRAM_ARCH=el9_amd64_gcc14          # the architecture of the release (echo $SCRAM_ARCH in the area)
source /cvmfs/cms.cern.ch/cmsset_default.sh
tar -xzf "$TARBALL"
cd CMSSW_*/src && scram b ProjectRename && eval "$(scramv1 runtime -sh)" && cd ../..

inputFile=$(sed -n "$((JOB + 1))p" "$FILELIST")
echo "Job $JOB, input file: $inputFile"

cmsDriver.py step2 --processName=HLTX -n -1 --nThreads 4 \
    -s L1TrackTrigger,L1,L1P2GT:v0p0_2026,HLT:@relvalRun4,VALIDATION:@hltValidation,NANO:@Phase2HLTVal+@Phase2L1DPG \
    --procModifiers nano_l1_hlt \
    --conditions auto:phase2_realistic_T35 \
    --inputCommands='keep *, drop *_hlt*_*_HLT' \
    --datatier NANOAODSIM --eventcontent NANOAODSIM \
    --geometry ExtendedRun4D128 --era Phase2C26I13M9 \
    --customise HLTrigger/Configuration/customizeHLTforCMSSW.customizeHLTforL1P2GTv0p0_2026,SLHCUpgradeSimulations/Configuration/aging.customise_aging_1000,Configuration/DataProcessing/Utils.addMonitoring,L1Trigger/Configuration/customisePhase2TTOn110.customisePhase2TTOn110 \
    --customise_commands='process.hltTriggerObjP4Table.triggerEvent=cms.InputTag("hltTriggerSummaryAOD","","@currentProcess"); process.l1tSC8PFL1PuppiEmulator.doMass = cms.bool(True); process.l1tSC8PFL1PuppiCorrectedEmulator.doMass = cms.bool(True); process.NANOAODSIMoutput.outputCommands = cms.untracked.vstring("drop *", "keep edmTriggerResults_TriggerResults__HLTX", "keep edmTriggerResults_l1tP2GTTrigConvert__HLTX", "keep nanoaodFlatTable_hltTriggerObjP4Table_*_*", "keep nanoaodUniqueString_nanoMetadata_*_*");' \
    --filein "root://cms-xrd-global.cern.ch/$inputFile" --fileout file:step2.root \
    --python_filename rerun_L1_HLT_NANO_cfg.py --no_exec
cmsRun rerun_L1_HLT_NANO_cfg.py

xrdcp -f step2.root "$OUTPUT/$(basename "$inputFile")"
```

The `cmsDriver.py` options must match the samples (geometry, era, conditions) and the menu (the `-s` steps, the L1 menu and its customisation). To test the script on lxplus before submitting, run it in an empty directory with the tarball and the file list, after changing `cmsRun` to `cmsRun -n 10`.

To reduce the output size, the NanoAOD output sample is here configured to only keep the L1/HLT trigger flags and the TriggerObject with the customisation:
```
process.NANOAODSIMoutput.outputCommands = cms.untracked.vstring("drop *", "keep edmTriggerResults_TriggerResults__HLTX", "keep edmTriggerResults_l1tP2GTTrigConvert__HLTX", "keep nanoaodFlatTable_hltTriggerObjP4Table_*_*", "keep nanoaodUniqueString_nanoMetadata_*_*");'
```
Rempve it if you want to also save all the L1 and HLT objects (not required for the rate estimate studies).

### 5. Prepare `$BASE/production/submit.jdl`

The submission script defines the condor submission settings.

```text
universe                = vanilla
executable              = submit.sh
tarball                 = Prod_CMSSW_20_1_0_pre6.tgz
arguments               = $(Process) $(filelist) $(output) $(tarball)
should_transfer_files   = YES
transfer_input_files    = root://eosuser.cern.ch/<$OUT>/CondorConfig/$(tarball), $(filelist)
transfer_output_files   = ""
when_to_transfer_output = ON_EXIT
x509userproxy           = $ENV(X509_USER_PROXY)
output                  = logs/$(filelist).$(Process).out
error                   = logs/$(filelist).$(Process).err
log                     = logs/$(filelist).log
request_cpus            = 4
request_memory          = 8 GB
+MaxRuntime             = 14400
+REQUIRED_OS            = "el9"
queue $(njobs)
```

Write the EOS path of step 3 in place of `<$OUT>` (condor does not read shell variables here). The `request_cpus` must match `--nThreads` in `submit.sh`.

The file list, output directory, number of jobs, and CMSSW tarball are given on the `condor_submit` command line.

### 6. Submit to condor

```bash
cd $BASE/production && mkdir -p logs
XRD=root://eoscms.cern.ch/$OUT      # root://eosuser.cern.ch/$OUT for an $OUT under /eos/user

mkdir -p \
  $OUT/QCD_Pt-15to20_EMEnriched_TuneCP5_14TeV_pythia8/OutNano \
  $OUT/QCD_Pt-20To30_TuneCP5_14TeV-pythia8/OutNano \
  $OUT/QCD_Pt-30To50_TuneCP5_14TeV-pythia8/OutNano \
  $OUT/QCD_Pt-50To80_TuneCP5_14TeV-pythia8/OutNano \
  $OUT/QCD_Pt-80To120_TuneCP5_14TeV-pythia8/OutNano \
  $OUT/QCD_Pt-120To170_TuneCP5_14TeV-pythia8/OutNano \
  $OUT/QCD_Pt-170To300_TuneCP5_14TeV-pythia8/OutNano \
  $OUT/QCD_Pt-300To470_TuneCP5_14TeV-pythia8/OutNano \
  $OUT/QCD_Pt-470To600_TuneCP5_14TeV-pythia8/OutNano \
  $OUT/QCD_Pt-600ToInf_TuneCP5_14TeV-pythia8/OutNano \
  $OUT/WJetsToLNu_TuneCP5_14TeV-amcatnloFXFX-pythia8/OutNano \
  $OUT/DYToLL_M-10To50_TuneCP5_14TeV-pythia8/OutNano \
  $OUT/DYToLL_M-50_TuneCP5_14TeV-pythia8/OutNano

condor_submit submit.jdl filelist=QCD_Pt-15to20_EMEnriched_TuneCP5_14TeV_pythia8.txt output=$XRD/QCD_Pt-15to20_EMEnriched_TuneCP5_14TeV_pythia8/OutNano njobs=$(wc -l < QCD_Pt-15to20_EMEnriched_TuneCP5_14TeV_pythia8.txt)
condor_submit submit.jdl filelist=QCD_Pt-20To30_TuneCP5_14TeV-pythia8.txt output=$XRD/QCD_Pt-20To30_TuneCP5_14TeV-pythia8/OutNano njobs=$(wc -l < QCD_Pt-20To30_TuneCP5_14TeV-pythia8.txt)
condor_submit submit.jdl filelist=QCD_Pt-30To50_TuneCP5_14TeV-pythia8.txt output=$XRD/QCD_Pt-30To50_TuneCP5_14TeV-pythia8/OutNano njobs=$(wc -l < QCD_Pt-30To50_TuneCP5_14TeV-pythia8.txt)
condor_submit submit.jdl filelist=QCD_Pt-50To80_TuneCP5_14TeV-pythia8.txt output=$XRD/QCD_Pt-50To80_TuneCP5_14TeV-pythia8/OutNano njobs=$(wc -l < QCD_Pt-50To80_TuneCP5_14TeV-pythia8.txt)
condor_submit submit.jdl filelist=QCD_Pt-80To120_TuneCP5_14TeV-pythia8.txt output=$XRD/QCD_Pt-80To120_TuneCP5_14TeV-pythia8/OutNano njobs=$(wc -l < QCD_Pt-80To120_TuneCP5_14TeV-pythia8.txt)
condor_submit submit.jdl filelist=QCD_Pt-120To170_TuneCP5_14TeV-pythia8.txt output=$XRD/QCD_Pt-120To170_TuneCP5_14TeV-pythia8/OutNano njobs=$(wc -l < QCD_Pt-120To170_TuneCP5_14TeV-pythia8.txt)
condor_submit submit.jdl filelist=QCD_Pt-170To300_TuneCP5_14TeV-pythia8.txt output=$XRD/QCD_Pt-170To300_TuneCP5_14TeV-pythia8/OutNano njobs=$(wc -l < QCD_Pt-170To300_TuneCP5_14TeV-pythia8.txt)
condor_submit submit.jdl filelist=QCD_Pt-300To470_TuneCP5_14TeV-pythia8.txt output=$XRD/QCD_Pt-300To470_TuneCP5_14TeV-pythia8/OutNano njobs=$(wc -l < QCD_Pt-300To470_TuneCP5_14TeV-pythia8.txt)
condor_submit submit.jdl filelist=QCD_Pt-470To600_TuneCP5_14TeV-pythia8.txt output=$XRD/QCD_Pt-470To600_TuneCP5_14TeV-pythia8/OutNano njobs=$(wc -l < QCD_Pt-470To600_TuneCP5_14TeV-pythia8.txt)
condor_submit submit.jdl filelist=QCD_Pt-600ToInf_TuneCP5_14TeV-pythia8.txt output=$XRD/QCD_Pt-600ToInf_TuneCP5_14TeV-pythia8/OutNano njobs=$(wc -l < QCD_Pt-600ToInf_TuneCP5_14TeV-pythia8.txt)
condor_submit submit.jdl filelist=WJetsToLNu_TuneCP5_14TeV-amcatnloFXFX-pythia8.txt output=$XRD/WJetsToLNu_TuneCP5_14TeV-amcatnloFXFX-pythia8/OutNano njobs=$(wc -l < WJetsToLNu_TuneCP5_14TeV-amcatnloFXFX-pythia8.txt)
condor_submit submit.jdl filelist=DYToLL_M-10To50_TuneCP5_14TeV-pythia8.txt output=$XRD/DYToLL_M-10To50_TuneCP5_14TeV-pythia8/OutNano njobs=$(wc -l < DYToLL_M-10To50_TuneCP5_14TeV-pythia8.txt)
condor_submit submit.jdl filelist=DYToLL_M-50_TuneCP5_14TeV-pythia8.txt output=$XRD/DYToLL_M-50_TuneCP5_14TeV-pythia8/OutNano njobs=$(wc -l < DYToLL_M-50_TuneCP5_14TeV-pythia8.txt)

condor_q
```

Each job processes one RAW file at pileup 200, which takes hours: raise `+MaxRuntime` if jobs are killed. When a cluster has finished, resubmit only the files without an output:

```bash
sample=DYToLL_M-50_TuneCP5_14TeV-pythia8
ls $OUT/$sample/OutNano > done.txt
grep -v -F -f done.txt $sample.txt > ${sample}_missing.txt
condor_submit submit.jdl filelist=${sample}_missing.txt output=$XRD/$sample/OutNano njobs=$(wc -l < ${sample}_missing.txt)
```

### 7. Catalog entries

Prepare a list for the re-processed files in [sample_catalog/Phase2.yaml](sample_catalog/Phase2.yaml). Each sample needs a RAW entry (the original dataset and its normalization) and an ntuples entry (the produced files).

```yaml
raw:
  DYToLL_M-50_TuneCP5_14TeV-pythia8:
    type: mc
    description: 14 TeV Pythia8 DYToLL_M-50, Phase-2 (GT auto:phase2_realistic_T35), original DIGI-RAW step
    inputs: ["/store/mc/Phase2Fall26DIGI/DYToLL_M-50_TuneCP5_14TeV-pythia8/GEN-SIM-DIGI-RAW/PU200_200X_mcRun4_realistic_v1_ext1-v1/"]
    normalization: {mode: cross_section, xsec_pb: 5.795, filter_eff: 1.0, target_lumi: 7.5}

ntuples:
  Phase2_DYToLL_M_50:
    raw: DYToLL_M-50_TuneCP5_14TeV-pythia8
    format: nano
    inputs: [<$OUT>/DYToLL_M-50_TuneCP5_14TeV-pythia8/OutNano/*.root]
    process: HLTX                 # --processName of the production
    l1_process: HLTX
    hlt_menu: null                # menu built in python, no ConfDB name
    global_tag: auto:phase2_realistic_T35
    complete: true                # required key; only used for data (lumi sections)
```

Use the cross section (and filter efficiency) of the generated sample. These ntuples keep every
processed event and have no `genEventCount`, so the normalization divides by the number of counted
events: rates can be measured while some production jobs are missing (only the statistics are
lower), as long as every output file was written completely. Output files that arrive after
`prepare` are not counted: use a new work dir to include them.

Prepare a config file for each sample inside the [configs](configs) folder:

```yaml
# configs/rates_Phase2_DYToLL_M_50.yaml
name: rates_Phase2_DYToLL_M_50
input:
  ntuples: Phase2_DYToLL_M_50
jobs: {events_per_job: 1000}
```

### 8. Measure the rates

Run the `./steamrates` event counting for each sample.

```bash
cd <path to>/SteamRatesEdmWorkflow
for s in DYToLL_M_50 DYToLL_M_10To50 WJetsToLNu QCD_Pt_20To30; do       # ... all the samples
  ./steamrates run configs/rates_Phase2_$s.yaml -w /eos/user/<l>/<user>/steamrates/work/Phase2_$s
done
```

### 9. Combine the samples

The samples are disjoint sets of events normalized to the same `target_lumi`, so their rates add up. `combine` sums the merged results of the work dirs: path and seed rates, pure rates, totals and overlap matrices (matched by name), with the uncertainties added in quadrature and the fractions recomputed.

```bash
./steamrates combine /eos/user/<l>/<user>/steamrates/work/Phase2_* -o /eos/user/<l>/<user>/steamrates/work/Phase2_MC_combined
./steamrates plots /eos/user/<l>/<user>/steamrates/work/Phase2_MC_combined
```

The output is `<output>/results/`, in the same format as `merge`, plus `samples.csv` (normalization and totals of each sample) and `paths_hlt_by_sample.csv` (the rate of every HLT path in every sample). It stops if the samples differ in normalization mode, `target_lumi` or merge settings, or if a sample is given twice. To change the merge settings (for example `merge.exclude`), re-merge every sample with the same settings first. Samples with missing jobs need `--allow-incomplete`.

## Documentation

| Document | For |
|---|---|
| [docs/WORKFLOW.md](docs/WORKFLOW.md) | How the workflow fits together: flow charts, commands, work dir, ntuple production, counting, merge definitions, outputs, data vs. MC, what replaced the legacy scripts |
| [configs/reference.yaml](configs/reference.yaml) | Every key of a measurement config, with its default; the other files in `configs/` are examples |
| [sample_catalog/](sample_catalog/) | The samples; browse with `./steamrates catalog list/show`; the schema is documented in [code/steamrates/setup/catalog.py](code/steamrates/setup/catalog.py) |
| [docs/FUN_FACTS.md](docs/FUN_FACTS.md) | Non-obvious findings about menus, prescales, normalization and lxplus, collected during the rewrite |
| [code/README.md](code/README.md) | For developers: package layout, tests, validation, file formats |
| [scripts/README.md](scripts/README.md) | Standalone tools: DAS file lists without cmsenv, `hltDiff` over two productions |
| [legacy/README.md](legacy/README.md) | The old workflow |
| `./steamrates <command> --help` | Options of each command |

## Repository layout

```text
steamrates          the command (./steamrates <command> ...)
configs/            example measurement configs; reference.yaml lists every key
sample_catalog/     RAW inputs and ntuples, with what the normalization needs (maintained by STEAM)
docs/               WORKFLOW.md, FUN_FACTS.md
scripts/            standalone tools
code/steamrates/    the Python package, one folder per step: setup/, production/, counting/, jobs/, merging/
code/tests/         unit tests (python3 -m pytest code/tests)
code/validation/    comparisons with the legacy workflow and FWLite
legacy/             the old workflow (kept for comparisons, to be removed)
```

## ToDo

Feedback, bug reports and PRs are welcome. Planned, roughly in order:

**Next**
- Pure rates of paths with respect to the other paths of the same stream.
- Prescales applied at merge time. MC menus have no prescales, so about ten paths fire in every
  event (totals are 100 %, pure rates of standard paths ~0); the same would allow other HLT and L1
  prescale columns.
- The merge as an HTCondor job, and a JSON schema, for a website to store and compare measurements.
- Ntuple production in the common L1+HLT ntuple format (Run-3 re-HLT NanoAOD, Phase-2) once it is
  settled, and MC production (GEN-SIM-DIGI-RAW: no lumi JSON; keep generator weights and pileup).
- Central ntuples in a STEAM area readable by everyone (some catalog entries point to private areas).

**Later**
- Combining several work dirs (e.g. pT-binned QCD MC).
- PAG/POG groups (the hand-made STEAM map, see `legacy/STEAM_maps/SteamDB.py`).
- Per-filter rates (needs the last-module index per path: in the EDM ntuples, not in NanoAOD).
- Per-lumi-section luminosity and prescale weights (brilcalc/OMS).
- Sample prescale derived from the menu (HLTPrescaler × HLTL1NumberFilter × dataset prescale).
- Event sizes for the bandwidth columns (0 for now).
- Datasets with "smart" prescales in their trigger conditions (HLTMonitor, ExpressPhysics,
  EventDisplay): estimates from NanoAOD without `Dataset_` bits are too high.
- RAW file lists stored in the catalog (`file_list`) for exact reproducibility; DAS queries for ntuples.
- Faster MC merges (one pass when count = Σw = Σw²; bincount for weighted MC).
- Readability review of the code; compare `plots` with the legacy `Draw.py` figures.
- Remove `legacy/` once users have switched (the MC cross-section map `legacy/MCDatasets/` may still be useful).

**Known limitations**
- HTCondor has been tested from EOS work dirs (eossubmit) only, not from AFS.
- EOS: outputs that condor transfers back can become visible late on the lxplus node that waits for
  them (seen once for more than 5 minutes). `run --condor` then stops before the merge ("no output
  arrived"). Check with `status` later, and run `merge` once all jobs show as done; submitting again
  while the files are still invisible would run those jobs again.
- Preparing a production stage writes one small job file per RAW file: ~4 min for 3534 jobs on EOS.
- Work dirs prepared before the restructure of December 2026 cannot run new jobs with the current
  code (`status`, `merge` and `plots` work): use a new work dir.
- Counting jobs used ~4× more CPU on batch nodes than locally (not investigated).
- The `metBx`/`muonBx` histograms of the legacy merge are not produced (they can be re-added if needed).
