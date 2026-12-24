#!/bin/bash

# Same as start_bias_field.sh, but runs SPM in GNU Octave (no MATLAB license needed).
# Usage: start_bias_field_octave.sh file.nii   -> writes bico_file.nii
# Override SPM location with: SPM_DIR=/path/to/spm start_bias_field_octave.sh file.nii

SPM_DIR=${SPM_DIR:-$HOME/spm25}

echo "fange an"

cp $1 uncorr.nii

echo "get SPM bias field batch"
cp /Users/administrator/Git/repository/bias_field_corr/Bias_field_script_job.m ./Bias_field_script_job.m
octave-cli --no-window-system --eval "more off; addpath('$SPM_DIR'); Bias_field_script_job"

3dcalc -a muncorr.nii -prefix muncorr.nii -overwrite -expr 'a' -datum short

mv muncorr.nii bico_$1

rm uncorr.nii

#rm c*uncorr.nii

echo "und tschuess"
