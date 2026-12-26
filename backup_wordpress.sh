#!/bin/bash
# Run on the Mac. Copies the DreamHost site and the WordPress.com export to ~/layerfMRIWordpress.
# Safe to run again: it only downloads what changed and never deletes older backups.
SRC="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HOME/layerfMRIWordpress"
HOST="renzohuber@iad1-shared-b7-42.dreamhost.com"
STAMP=$(date +%Y-%m-%d_%H%M)
stop() { echo "STOPPED: $1"; exit 1; }

TMPS=$(mktemp -d /tmp/lfmri.XXXXXX) || stop "no temporary folder"
CTL="$TMPS/s"
trap 'ssh -o ControlPath="$CTL" -O exit "$HOST" 2>/dev/null; rm -rf "$TMPS"' EXIT

mkdir -p "$DEST/database" "$DEST/site" "$DEST/wordpress.com_export" || stop "could not create $DEST"
chmod 700 "$DEST"

echo "== 1/4 Log in to the server (one password)"
ssh -o ControlMaster=yes -o ControlPath="$CTL" -o ControlPersist=2h -o ServerAliveInterval=30 "$HOST" true || stop "login failed"

echo "== 2/4 Database"
ssh -o ControlPath="$CTL" "$HOST" "bash -lc 'cd ~/layerfmri.dreamhosters.com && wp db export ~/layerfmri_import/site_$STAMP.sql'" || stop "database export failed"
rsync -a -e "ssh -o ControlPath=$CTL" "$HOST:layerfmri_import/site_$STAMP.sql" "$DEST/database/" || stop "database download failed"
tail -c 200 "$DEST/database/site_$STAMP.sql" | grep -q "Dump completed" || echo "WARNING: could not confirm that the database file is complete"

echo "== 3/4 Site files (about 1.3 GB the first time)"
rsync -av --partial -e "ssh -o ControlPath=$CTL" "$HOST:layerfmri.dreamhosters.com/" "$DEST/site/" || stop "file download failed, run this again to continue"

echo "== 4/4 WordPress.com export"
rsync -a "$SRC/" "$DEST/wordpress.com_export/" || stop "could not copy the export"

echo "== Result"
echo "media files: $(find "$DEST/site/wp-content/uploads" -type f | wc -l | tr -d ' ')"
echo "total size: $(du -sh "$DEST" | cut -f1)"
echo "BACKUP DONE: $DEST"
