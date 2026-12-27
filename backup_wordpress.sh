#!/bin/bash
# Backs up the WordPress site layerfmri.com from its server to ~/layerfMRIWordpress on this Mac.
# Run it from anywhere. Safe to repeat: it downloads only what changed and never deletes older backups.
#
# Needs an entry called "layerfmri" in ~/.ssh/config (server name, user and key).
# No server name, user name or password is stored in this file.
HOST="layerfmri"
SITE="layerfmri.com"
DEST="$HOME/layerfMRIWordpress"
STAMP=$(date +%Y-%m-%d_%H%M%S)
DUMP="backup_$STAMP.sql"
stop() { echo "STOPPED: $1"; exit 1; }

# Without the entry, ssh would look for a computer that is literally called "layerfmri"
[ "$(ssh -G "$HOST" 2>/dev/null | awk '$1=="hostname"{print $2}')" != "$HOST" ] || stop "no entry called $HOST in ~/.ssh/config"

# Keep the Mac awake until this script ends
command -v caffeinate >/dev/null && caffeinate -i -w $$ &

TMPS=$(mktemp -d /tmp/lfmri.XXXXXX) || stop "no temporary folder"
CTL="$TMPS/s"
trap 'ssh -o ControlPath="$CTL" -O exit "$HOST" 2>/dev/null; rm -rf "$TMPS"' EXIT

mkdir -p "$DEST/database" "$DEST/site" || stop "could not create $DEST"
chmod 700 "$DEST"

echo "== 1/3 Log in to the server"
ssh -o ControlMaster=yes -o ControlPath="$CTL" -o ControlPersist=2h -o ServerAliveInterval=30 "$HOST" true || stop "login failed"

echo "== 2/3 Database"
ssh -o ControlPath="$CTL" "$HOST" "bash -lc 'cd ~/$SITE && wp db export ~/$DUMP'" || stop "database export failed"
rsync -a -e "ssh -o ControlPath=$CTL" "$HOST:$DUMP" "$DEST/database/" || stop "database download failed"
[ -s "$DEST/database/$DUMP" ] || stop "database file is empty"
tail -c 200 "$DEST/database/$DUMP" | grep -q "Dump completed" || echo "WARNING: could not confirm that the database file is complete"
ssh -o ControlPath="$CTL" "$HOST" "rm -f ~/$DUMP"

echo "== 3/3 Site files"
rsync -a --partial --stats -e "ssh -o ControlPath=$CTL" "$HOST:$SITE/" "$DEST/site/" || stop "file download failed, run this again to continue"

echo "== Result"
echo "media files: $(find "$DEST/site/wp-content/uploads" -type f | wc -l | tr -d ' ')"
echo "total size: $(du -sh "$DEST" | cut -f1)"
echo "BACKUP DONE: $DEST"
