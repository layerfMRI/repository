#!/bin/bash
# Clean up a noisy activation map: keep only the rough areas with strong signal, positive or negative.
# usage: polish_me.sh activation_map.nii.gz
# output, next to the input: *_mask.nii.gz and *_masked.nii.gz (overwritten if they exist)
# Needs AFNI, which does not accept spaces in the path.
# The mask comes from the data itself, so use it for display, not for statistics.

[ -f "$1" ] || { echo "usage: polish_me.sh activation_map.nii.gz"; exit 1; }

out=${1%.gz}
out=${out%.nii}
tmp=${out}_polish_tmp.nii.gz
rm -f "${out}_mask.nii.gz" "${out}_masked.nii.gz"

# smoothing: 1 mm FWHM on the absolute value
3dmerge -overwrite -1abs -1blur_fwhm 1 -doall -datum float -prefix "$tmp" "$1"

# masking: threshold 2.25 (adjust to the units and noise of your map), clusters of at least 25 mm^3
# the cluster size is converted to voxels here, because -clust_vol is read as voxels in AFNI_25.0.07
nvox=$(3dinfo -voxvol "$tmp" | awk '{n = int(25 / $1 + 0.5); print (n < 2 ? 2 : n)}')
3dClusterize -overwrite -inset "$tmp" -ithr 0 -1sided RIGHT_TAIL 2.25 -NN 1 -clust_nvox $nvox -binary -pref_map "${out}_mask.nii.gz"
rm -f "$tmp"
[ -f "${out}_mask.nii.gz" ] || { echo "nothing survives the threshold, no output written"; exit 1; }

# applying mask: to the unsmoothed input
3dcalc -overwrite -a "$1" -m "${out}_mask.nii.gz" -expr 'ifelse(m,a,0)' -prefix "${out}_masked.nii.gz"
