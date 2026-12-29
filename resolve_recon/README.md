# RESOLVE offline reconstruction

Magnitude and phase reconstruction of Siemens RESOLVE (readout-segmented diffusion EPI) raw data (`meas.dat`), with the navigator correction of Porter & Heidemann 2009.

## Quick start

From the main folder of this repository:

```bash
./resolve_recon.sh /path/to/meas_MID00037_FID25851_xxx.dat          # full reconstruction
./resolve_recon.sh /path/to/meas_MID00037_FID25851_xxx.dat --test   # one slice, 4 volumes
./resolve_recon.sh --help
```

Requires Python 3 with `numpy`, `scipy`, `pandas`, `nibabel` and `matplotlib`.

## Output

- `recon/best_zf_{mag,phase}.nii.gz`: all volumes, using the best copy of every reacquired shot
- `recon/first_zf_{mag,phase}.nii.gz`: all volumes, ignoring reacquired shots (use this for time series)
- `recon/*_pocs_*`: the same with POCS instead of zero filling for the missing readout segments
- `timing/volume_timing.csv`, `timing/timing.png`: start time of every volume
- `twix_mdh/`: scan headers and protocol

## Scripts used by `resolve_recon.sh`

| Script | Purpose |
|---|---|
| `analysis_02_parse_twix_mdh.py` | read the scan headers |
| `analysis_11_recon_timeseries.py` | reconstruction (imports functions from `analysis_04_recon_resolve.py`) |
| `analysis_12_timing.py` | volume timing |

The other scripts are the development history: loop structure, navigator diagnostics and comparison of correction methods. They are written for specific scans and expect the data in `resolve_recon/raw/`. The scripts in `legacy_MID40/` still use the nominal k-space grid from the header, which was wrong for later scans.

## Which protocols work

Read from the raw data, free to change: b-values, diffusion directions, number of slices, repetitions, readout segments, matrix, FOV, TR, TE and coils.

- **Tested on real scans:** 1 mm, 7 segments, 15 slices, 40 volumes, 63 channels (phantom); 1.6 x 2.1 mm, 5 segments, 23 and 33 slices, b0 + 3 directions, 32 channels (in vivo).
- **Tested by removing or relabelling data of a real scan:** 1 and 4 slices, 1 to 5 volumes, no b0, 6 b-values. Timing only: 6 directions.
- **Not tested:** 3 segments, readout partial Fourier off, several concatenations, sagittal or coronal slices.
- **Not supported:** GRAPPA factors other than 3, SMS, readout gradients with a flat top.
- Without a b0, the lowest b-value is the reference for the coil combination and the phase.
- All volumes of a slice are held in memory. Use fewer workers for long series with many channels.
- The absolute left-right image scale has not been checked against scanner images.
