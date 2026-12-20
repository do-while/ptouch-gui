#!/bin/sh
# Trägt den Etikettendruck ins Anwendungsmenü ein (nur für den angemeldeten Benutzer).
#   ./installieren.sh             installieren
#   ./installieren.sh entfernen   wieder entfernen
set -eu

id="de.local.PtouchGui"
quelle=$( cd "$( dirname "$0" )" && pwd )
daten="${XDG_DATA_HOME:-$HOME/.local/share}"
starter="$daten/applications/$id.desktop"
icon="$daten/icons/hicolor/scalable/apps/$id.svg"

if [ "${1:-}" = "entfernen" ]
then
    rm -f "$starter" "$icon"
    echo "Entfernt."
    exit 0
fi

mkdir -p "$( dirname "$starter" )"
# Falls von einer früheren Installation noch eine Icon-Kopie da ist
rm -f "$icon"

cat > "$starter" <<EOF
[Desktop Entry]
Type=Application
Name=Etikettendruck
Comment=Etiketten mit dem Brother P-touch drucken
Exec=python3 "$quelle/ptouch_gui.py"
Icon=$quelle/ptouch-gui.svg
Terminal=false
Categories=Utility;
Keywords=Etikett;Label;Brother;P-touch;
StartupNotify=true
EOF

echo "Installiert: $starter"
