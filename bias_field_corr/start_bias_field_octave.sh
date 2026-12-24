#!/bin/bash

# Same as start_bias_field.sh, but runs SPM in GNU Octave (no MATLAB license needed).
# Usage: start_bias_field_octave.sh file.nii      -> writes bico_file.nii
#        start_bias_field_octave.sh file.nii.gz   -> writes bico_file.nii.gz
# Override SPM location with: SPM_DIR=/path/to/spm start_bias_field_octave.sh file.nii

SPM_DIR=${SPM_DIR:-$HOME/spm25}

echo "fange an"

# SPM can't read .nii.gz, so unzip into uncorr.nii; the output keeps the input's extension
if [[ $1 == *.gz ]]; then
  gunzip -c $1 > uncorr.nii
else
  cp $1 uncorr.nii
fi

echo "get SPM bias field batch"
cp /Users/administrator/Git/repository/bias_field_corr/Bias_field_script_job.m ./Bias_field_script_job.m
octave-cli --no-window-system --eval "more off; addpath('$SPM_DIR'); Bias_field_script_job"

3dcalc -a muncorr.nii -prefix bico_$1 -overwrite -expr 'a' -datum short

rm uncorr.nii muncorr.nii

#rm c*uncorr.nii

echo "und tschuess"
