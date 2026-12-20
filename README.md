# Etikettendruck – GUI für den Brother P-touch P700 unter Ubuntu

Eine kleine GTK4/libadwaita-Oberfläche für das Kommandozeilenprogramm
[`ptouch-print`](https://git.familie-radermacher.ch/linux/ptouch-print.git) von Dominic Radermacher.

![Bildschirmfoto](docs/screenshot.png)

## Funktionen

- Live-Vorschau, die genau dem Ausdruck entspricht
- Bis zu 8 Zeilen mit gleichmäßigem Zeilenabstand
- Schriftart, fett, Größe automatisch oder von Hand
- Einstellbarer Rand links und rechts
- Logo (PNG, JPG, SVG) vor und/oder hinter dem Text, mit einstellbarem Abstand
- Anzahl, Schnittmarke, Kettendruck („Band sparen“)
- Erkennt Drucker und eingelegte Bandbreite (3,5 bis 24 mm)
- Vorlagen speichern, laden und löschen

## Voraussetzungen

Ubuntu mit GTK ab 4.12 und libadwaita ab 1.5:

```bash
sudo apt install python3 python3-gi python3-pil \
    gir1.2-gtk-4.0 gir1.2-adw-1 librsvg2-common \
    fontconfig fonts-dejavu-core
```

### ptouch-print

Die Oberfläche wurde mit `ptouch-print` **v1.6 (Stand `aa5392b`)** getestet.
Neuere Versionen kennen die benutzten Optionen weiterhin, schneiden beim P700 aber
möglicherweise anders (der Vorschnitt ist dort nur noch auf Wunsch aktiv). Mit ihnen
ist die Oberfläche noch nicht getestet.

```bash
sudo apt install git build-essential cmake gettext pkg-config \
    libgd-dev libusb-1.0-0-dev
git clone https://git.familie-radermacher.ch/linux/ptouch-print.git
cd ptouch-print
git checkout aa5392b
cmake -B build
cmake --build build
sudo cmake --install build
```

Danach den Drucker neu anstecken. Zum Prüfen:

```bash
ptouch-print --info
```

Meldet der Befehl `LIBUSB_ERROR_ACCESS`, fehlt die udev-Regel aus dem Ordner `udev/`
von `ptouch-print`.

## Installation

```bash
git clone https://github.com/do-while/ptouch-gui.git
cd ptouch-gui
./installieren.sh
```

Damit erscheint „Etikettendruck“ im Anwendungsmenü. Der Starter zeigt auf den
jetzigen Ordner – nach einem Verschieben das Skript erneut ausführen.
Entfernen mit `./installieren.sh entfernen`.

Ohne Installation starten:

```bash
python3 ptouch_gui.py
```

## Hinweise

- **Editor Lite:** Leuchtet am P700 die LED „Editor Lite“, die Taste gedrückt halten,
  bis sie ausgeht. Sonst meldet sich der Drucker als USB-Laufwerk und wird nicht gefunden.
- **Vorlauf:** Der Drucker schiebt vor jedem Etikett gut 2 cm Band nach (Abstand zwischen
  Druckkopf und Messer). Mit „Band sparen“ entfällt das zwischen aufeinanderfolgenden
  Etiketten; das letzte bleibt dann bis zum nächsten Druck im Gerät.
- **Logos:** Der Drucker kann nur Schwarz und Weiß. Kräftige Farben werden schwarz,
  helle weiß. Fotos und Farbverläufe eignen sich nicht.

## Eigene Daten

Diese Dateien entstehen beim Benutzen und werden nicht ins Repository übernommen
(siehe `.gitignore`):

| Datei / Ordner      | Inhalt                               |
|---------------------|--------------------------------------|
| `vorlagen.json`     | gespeicherte Etiketten               |
| `einstellungen.json`| zuletzt benutzter Logo-Ordner        |
| `logos/`            | eigene Logo-Dateien                  |

Wer sie sichern möchte, sollte das getrennt tun.

Als Muster liegen `vorlagen.beispiel.json` und `einstellungen.beispiel.json` bei.
Die Beispielvorlagen lassen sich so übernehmen (überschreibt eigene Vorlagen nicht):

```bash
cp -n vorlagen.beispiel.json vorlagen.json
```

## Lizenz

MIT, siehe [LICENSE](LICENSE).

`ptouch-print` ist ein eigenständiges Programm von Dominic Radermacher unter der GPLv3.
Es ist nicht Teil dieses Repositorys und wird nur aufgerufen.
