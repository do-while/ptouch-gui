#!/usr/bin/env python3
"""Grafische Oberfläche für ptouch-print (Brother P-touch P700)."""

import functools
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import gi

gi.require_version( "Gtk", "4.0" )
gi.require_version( "Adw", "1" )

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk
from PIL import Image, ImageDraw, ImageFont

# Bandbreite: Name, bedruckbare Höhe in Pixeln, Breite in mm
BAENDER = [
    ( "3,5 mm",  24,  3.5 ),
    ( "6 mm",    32,  6.0 ),
    ( "9 mm",    50,  9.0 ),
    ( "12 mm",   76, 12.0 ),
    ( "18 mm",  120, 18.0 ),
    ( "24 mm",  128, 24.0 ),
]

DPI        = 180
MAX_ZEILEN = 8
ZOOM       = 2
SCHRIFT    = "DejaVu Sans"
ABSTAND    = 1.2    # Zeilenabstand als Vielfaches der Schriftgröße
ABFRAGE    = 3      # Sekunden zwischen zwei Statusabfragen
LOGO_LUFT  = 2      # Vorgabe: Abstand zwischen Logo und Text in mm
SEITEN     = ( "links", "rechts" )
SCHWELLEN  = ( 180, 240 )   # dunkler als dieser Grauwert wird gedruckt

ORDNER   = Path( __file__ ).resolve( ).parent
VORLAGEN = ORDNER / "vorlagen.json"
LOGOS    = ORDNER / "logos"
MERKER   = ORDNER / "einstellungen.json"

# Immer nur ein Zugriff auf den Drucker gleichzeitig
USB_SPERRE = threading.Lock( )

CSS = """
.band
{
    background: white;
    border-radius: 3px;
    box-shadow: 0 2px 8px rgba( 0, 0, 0, 0.35 );
}
"""


class Fehler( Exception ):
    pass


def starte( args: list, timeout: int = 10 ) -> subprocess.CompletedProcess:
    try:
        return subprocess.run( [ "ptouch-print", *args ],
                               capture_output = True,
                               text           = True,
                               errors         = "replace",
                               timeout        = timeout )
    except FileNotFoundError:
        raise Fehler( "ptouch-print ist nicht installiert." )
    except subprocess.TimeoutExpired:
        raise Fehler( "ptouch-print antwortet nicht." )


def schriftfamilien( ) -> list:
    """Alle skalierbaren Schriften, die Deutsch darstellen können."""
    lauf = subprocess.run( [ "fc-list", ":lang=de:scalable=true", "--format", "%{family[0]}\\n" ],
                           capture_output = True,
                           text           = True )

    return sorted( set( lauf.stdout.split( "\n" ) ) - { "" }, key = str.casefold ) or [ SCHRIFT ]


@functools.lru_cache( )
def schrift_datei( familie: str, fett: bool ) -> tuple:
    """Liefert ( Datei, Index ) zu Familie und Schnitt."""
    muster = re.sub( r"([\\\-:,])", r"\\\1", familie ) + ( ":bold" if fett else ":regular" )
    lauf   = subprocess.run( [ "fc-match", "--format", "%{file}\\n%{index}", muster ],
                             capture_output = True,
                             text           = True )
    datei, index = lauf.stdout.split( "\n" )

    return datei, int( index )


def lade_schrift( familie: str, fett: bool, groesse: int ) -> ImageFont.FreeTypeFont:
    datei, index = schrift_datei( familie, fett )
    schrift      = ImageFont.truetype( datei, groesse, index = index & 0xFFFF )

    # Variable Schriften: der Schnitt steckt in den oberen Bits des Index
    if( index >> 16 ):
        schrift.set_variation_by_name( schrift.get_variation_names( )[ ( index >> 16 ) - 1 ] )

    return schrift


def satz( zeilen: list, familie: str, fett: bool, groesse: int ) -> tuple:
    """Berechnet Schrift, Zeilenschritt und Umriss des Textblocks."""
    schrift = lade_schrift( familie, fett, groesse )
    schritt = round( groesse * ABSTAND )
    boxen   = [ schrift.getbbox( z, mode = "1", anchor = "ls" ) for z in zeilen ]
    muster  = schrift.getbbox( "Hg", mode = "1", anchor = "ls" )
    letzte  = ( len( zeilen ) - 1 ) * schritt

    # "Hg" als Maß, damit die Größe nicht bei jedem Buchstaben springt
    links  = min( b[ 0 ] for b in boxen )
    rechts = max( b[ 2 ] for b in boxen )
    oben   = min( muster[ 1 ], boxen[ 0 ][ 1 ] )
    unten  = letzte + max( muster[ 3 ], boxen[ -1 ][ 3 ] )

    return schrift, schritt, ( links, oben, rechts, unten )


def logo_ordner( ) -> Path:
    """Ordner des zuletzt gewählten Logos, sonst logos/."""
    try:
        ordner = Path( json.loads( MERKER.read_text( encoding = "utf-8" ) )[ "logo_ordner" ] )

        if( ordner.is_dir( ) ):
            return ordner
    except( OSError, ValueError, KeyError, TypeError ):
        pass

    return LOGOS


def merke_logo_ordner( ordner: Path ) -> None:
    try:
        MERKER.write_text( json.dumps( { "logo_ordner": str( ordner ) }, ensure_ascii = False ),
                           encoding = "utf-8" )
    except OSError:
        pass        # Dann wird beim nächsten Mal eben nicht vorausgewählt


def lade_logo( datei: str, hoehe: int ) -> Image.Image:
    """Liefert die dunklen Flächen des Logos als Maske in Bandhöhe."""
    try:
        # Erst groß laden, damit auch SVG nach dem Beschneiden scharf bleibt
        pixel = GdkPixbuf.Pixbuf.new_from_file_at_scale( str( ORDNER / datei ), -1, hoehe * 4, True )
    except GLib.Error:
        raise Fehler( f"Logo „{Path( datei ).name}“ ist nicht lesbar." )

    art     = "RGBA" if pixel.get_has_alpha( ) else "RGB"
    schritt = pixel.get_rowstride( )
    daten   = pixel.read_pixel_bytes( ).get_data( )
    daten  += bytes( schritt * pixel.get_height( ) - len( daten ) )
    logo    = Image.frombytes( art, ( pixel.get_width( ), pixel.get_height( ) ), daten, "raw", art, schritt )

    # Durchsichtiges wird weiß
    weiss = Image.new( "RGBA", logo.size, "white" )
    grau  = Image.alpha_composite( weiss, logo.convert( "RGBA" ) ).convert( "L" )
    # Helle Farben (z. B. Gelb) zählen nur, wenn es sonst nichts zu drucken gäbe
    for schwelle in SCHWELLEN:
        kasten = grau.point( lambda w: 255 if w < schwelle else 0 ).getbbox( )

        if( kasten ):
            break

    if( not kasten ):
        raise Fehler( f"Logo „{Path( datei ).name}“ ist fast weiß, es gibt nichts zu drucken." )

    grau   = grau.crop( kasten )
    breite = max( 1, round( grau.width * hoehe / grau.height ) )
    grau   = grau.resize( ( breite, hoehe ), Image.Resampling.LANCZOS )

    return grau.point( lambda w: 255 if w < schwelle else 0, "1" )


def erzeuge_bild( zeilen: list, hoehe: int, ziel: Path,
                  familie: str = SCHRIFT, fett: bool = False, groesse: int = 0,
                  rand_mm: int = 0, logos: tuple = ( "", "" ),
                  luft_mm: int = LOGO_LUFT ) -> int:
    """Schreibt den Text als 2-Farben-PNG. groesse 0 = automatisch.
    Liefert die verwendete Schriftgröße."""
    try:
        # Größte Schrift suchen, bei der alle Zeilen auf das Band passen
        passend = hoehe * 2

        while( passend > 4 ):
            _, _, ( _, oben, _, unten ) = satz( zeilen, familie, fett, passend )

            if( unten - oben <= hoehe ):
                break

            passend -= 1

        if( groesse > passend ):
            raise Fehler( f"Schrift zu groß für dieses Band – höchstens {passend} möglich." )

        groesse = groesse or passend

        schrift, schritt, ( links, oben, rechts, unten ) = satz( zeilen, familie, fett, groesse )
    except( OSError, ValueError ):
        raise Fehler( f"Schrift „{familie}“ kann nicht verwendet werden." )

    bild = Image.new( "P", ( max( 1, round( rechts - links ) ), hoehe ), 0 )
    bild.putpalette( [ 255, 255, 255, 0, 0, 0 ] )

    stift          = ImageDraw.Draw( bild )
    stift.fontmode = "1"
    y              = ( hoehe - ( unten - oben ) ) // 2 - oben

    for nr, zeile in enumerate( zeilen ):
        stift.text( ( -links, y + nr * schritt ), zeile, font = schrift, fill = 1, anchor = "ls" )

    # Logo links, Text, Logo rechts nebeneinander, außen der Rand
    vorne, hinten = [ lade_logo( l, hoehe ) if l else None for l in logos ]
    rand          = round( rand_mm * DPI / 25.4 )
    luft          = round( luft_mm * DPI / 25.4 )
    teile         = [ t for t in ( vorne, bild, hinten ) if t ]
    breite        = sum( t.width for t in teile ) + luft * ( len( teile ) - 1 ) + 2 * rand

    ganz = Image.new( "P", ( breite, hoehe ), 0 )
    ganz.putpalette( [ 255, 255, 255, 0, 0, 0 ] )
    x = rand

    for teil in teile:
        if( teil is bild ):
            ganz.paste( teil, ( x, 0 ) )
        else:
            ganz.paste( 1, ( x, 0 ), teil )

        x += teil.width + luft

    ganz.save( ziel )

    return groesse


def drucker_status( ) -> tuple:
    """Liefert ( Index in BAENDER oder None, Meldung )."""
    try:
        with USB_SPERRE:
            lauf = starte( [ "--info" ] )
    except Fehler as fehler:
        return None, str( fehler )

    ausgabe = lauf.stdout + lauf.stderr

    if( "LIBUSB_ERROR_ACCESS" in ausgabe ):
        return None, "Keine Berechtigung für den USB-Zugriff (udev-Regel fehlt)."

    if( lauf.returncode != 0 ):
        return None, "Nicht gefunden – eingeschaltet? Die LED „Editor Lite“ muss aus sein."

    treffer = re.search( r"printing width for this tape is (\d+)px", ausgabe )
    hoehe   = int( treffer.group( 1 ) ) if treffer else 0

    for nr, ( name, px, _ ) in enumerate( BAENDER ):
        if( px == hoehe ):
            return nr, f"Verbunden – {name}-Band eingelegt"

    return None, "Verbunden, aber kein Band erkannt."


def drucke( bild: Path, anzahl: int = 1, marke: bool = False, kette: bool = False ) -> None:
    args = [ "--copies", str( anzahl ) ] if anzahl > 1 else [ ]
    args += [ "--image", str( bild ) ]

    if( marke ):
        args.append( "--cutmark" )

    if( kette ):
        args.append( "--chain" )

    with USB_SPERRE:
        lauf = starte( args, timeout = 30 + 10 * anzahl )

    if( lauf.returncode != 0 ):
        meldung = ( lauf.stderr or lauf.stdout ).strip( ).split( "\n" )[ -1 ]
        raise Fehler( meldung or "Unbekannter Fehler" )


def lade_vorlagen( ) -> dict:
    try:
        daten = json.loads( VORLAGEN.read_text( encoding = "utf-8" ) )
    except FileNotFoundError:
        return { }
    except( OSError, ValueError ):
        raise Fehler( f"{VORLAGEN.name} ist nicht lesbar." )

    if( not isinstance( daten, dict ) ):
        raise Fehler( f"{VORLAGEN.name} hat ein unbekanntes Format." )

    return daten


def speichere_vorlagen( daten: dict ) -> None:
    # Erst daneben schreiben, damit ein Abbruch die alte Datei nicht zerstört
    neu = VORLAGEN.with_suffix( ".tmp" )

    try:
        neu.write_text( json.dumps( daten, ensure_ascii = False, indent = 4 ), encoding = "utf-8" )
        neu.replace( VORLAGEN )
    except OSError:
        raise Fehler( "Speichern nicht möglich." )


class Fenster( Adw.ApplicationWindow ):

    def __init__( self, app ):
        super( ).__init__( application    = app,
                           title          = "Etikettendruck",
                           default_width  = 900,
                           default_height = 985 )

        self.timer        = 0
        self.band_erkannt = False
        self.vorschau_ok  = False
        self.fragt_ab     = False
        self.druckt       = False
        self.auto_groesse = 32
        self.logos        = { seite: "" for seite in SEITEN }
        self.ordner       = tempfile.TemporaryDirectory( prefix = "ptouch-gui-" )

        # Vorschau
        self.bild = Gtk.Picture( can_shrink = False,
                                 halign     = Gtk.Align.CENTER,
                                 valign     = Gtk.Align.CENTER )

        self.band = Gtk.Box( halign  = Gtk.Align.CENTER,
                             valign  = Gtk.Align.CENTER,
                             visible = False )
        self.band.add_css_class( "band" )
        self.band.append( self.bild )

        self.rollbereich = Gtk.ScrolledWindow( child             = self.band,
                                               vscrollbar_policy = Gtk.PolicyType.NEVER,
                                               height_request    = 290 )

        self.info = Gtk.Label( wrap = True )
        self.info.add_css_class( "dim-label" )

        # Eingabe
        self.text = Gtk.TextView( top_margin    = 10,
                                  bottom_margin = 10,
                                  left_margin   = 10,
                                  right_margin  = 10,
                                  accepts_tab   = False )
        self.text.get_buffer( ).connect( "changed", self.geaendert )

        rahmen = Gtk.ScrolledWindow( child              = self.text,
                                     min_content_height = 110 )
        rahmen.add_css_class( "card" )

        # Schrift
        familien     = schriftfamilien( )
        self.schrift = Adw.ComboRow( title         = "Schriftart",
                                     model         = Gtk.StringList.new( familien ),
                                     expression    = Gtk.PropertyExpression.new( Gtk.StringObject, None, "string" ),
                                     enable_search = True )

        if( SCHRIFT in familien ):
            self.schrift.set_selected( familien.index( SCHRIFT ) )

        self.fett    = Adw.SwitchRow( title = "Fett" )
        self.auto    = Adw.SwitchRow( title = "Größe automatisch", active = True )
        self.groesse = Adw.SpinRow.new_with_range( 6, 300, 1 )
        self.groesse.set_title( "Schriftgröße" )
        self.groesse.set_sensitive( False )

        self.rand = Adw.SpinRow.new_with_range( 0, 50, 1 )
        self.rand.set_title( "Rand (mm)" )
        self.rand.set_subtitle( "Links und rechts" )
        self.rand.connect( "notify::value", self.geaendert )

        self.schrift.connect( "notify::selected", self.geaendert )
        self.fett.connect( "notify::active", self.geaendert )
        self.auto.connect( "notify::active", self.auto_geschaltet )
        self.groesse.connect( "notify::value", self.geaendert )

        # Druck
        self.breite = Adw.ComboRow( title = "Bandbreite",
                                    model = Gtk.StringList.new( [ b[ 0 ] for b in BAENDER ] ) )
        self.breite.set_selected( 3 )
        self.breite.connect( "notify::selected", self.geaendert )

        self.anzahl = Adw.SpinRow.new_with_range( 1, 50, 1 )
        self.anzahl.set_title( "Anzahl" )

        self.marke = Adw.SwitchRow( title    = "Schnittmarke",
                                    subtitle = "Gestrichelte Linie nach dem Text" )
        self.kette = Adw.SwitchRow( title    = "Band sparen",
                                    subtitle = "Kettendruck: ohne Vorschub und Schnitt am Ende" )

        spalten = Gtk.Box( spacing = 12, homogeneous = True )

        for titel, zeilen in ( ( "Schrift und Rand", ( self.schrift, self.fett, self.auto, self.groesse, self.rand ) ),
                               ( "Druck",   ( self.breite, self.anzahl, self.marke, self.kette ) ) ):
            gruppe = Adw.PreferencesGroup( title = titel, valign = Gtk.Align.START )

            for zeile in zeilen:
                gruppe.add( zeile )

            spalten.append( gruppe )

        # Status
        self.status = Adw.ActionRow( title = "Drucker", subtitle = "Wird gesucht …" )
        liste       = Gtk.ListBox( selection_mode = Gtk.SelectionMode.NONE )
        liste.add_css_class( "boxed-list" )
        liste.append( self.status )

        self.knopf = Gtk.Button( label = "Drucken", sensitive = False )
        self.knopf.add_css_class( "suggested-action" )
        self.knopf.connect( "clicked", self.drucken )

        inhalt = Gtk.Box( orientation   = Gtk.Orientation.VERTICAL,
                          spacing       = 12,
                          margin_top    = 18,
                          margin_bottom = 18,
                          margin_start  = 18,
                          margin_end    = 18 )

        ueberschrift = Gtk.Label( label  = f"Text (höchstens {MAX_ZEILEN} Zeilen)",
                                  xalign = 0 )
        ueberschrift.add_css_class( "heading" )

        for teil in ( self.rollbereich, self.info, ueberschrift, rahmen, spalten, liste ):
            inhalt.append( teil )

        ansicht = Adw.ToolbarView( content = Gtk.ScrolledWindow( child = Adw.Clamp( child        = inhalt,
                                                                                   maximum_size = 900 ) ) )
        kopf = Adw.HeaderBar( )
        kopf.pack_end( self.knopf )
        kopf.pack_start( self.vorlagen_knopf( ) )
        kopf.pack_start( self.logo_knopf( ) )
        ansicht.add_top_bar( kopf )

        self.meldungen = Adw.ToastOverlay( child = ansicht )
        self.set_content( self.meldungen )

        self.text.grab_focus( )
        self.aktualisieren( )

        self.abfragen( )
        GLib.timeout_add_seconds( ABFRAGE, self.abfragen )

    def vorlagen_knopf( self ) -> Gtk.MenuButton:
        self.name = Gtk.Entry( placeholder_text = "Name der Vorlage", hexpand = True )
        self.name.connect( "changed", self.name_geaendert )
        self.name.connect( "activate", self.vorlage_speichern )

        self.sichern = Gtk.Button( label = "Speichern", sensitive = False )
        self.sichern.connect( "clicked", self.vorlage_speichern )

        zeile = Gtk.Box( spacing = 6 )
        zeile.append( self.name )
        zeile.append( self.sichern )

        self.vorlagen = Gtk.ListBox( selection_mode = Gtk.SelectionMode.NONE )
        self.vorlagen.add_css_class( "boxed-list" )
        self.vorlagen.set_placeholder( Gtk.Label( label         = "Noch keine Vorlagen",
                                                  margin_top    = 12,
                                                  margin_bottom = 12 ) )

        rollen = Gtk.ScrolledWindow( child                    = self.vorlagen,
                                     hscrollbar_policy        = Gtk.PolicyType.NEVER,
                                     propagate_natural_height = True,
                                     max_content_height       = 360 )

        kasten = Gtk.Box( orientation   = Gtk.Orientation.VERTICAL,
                          spacing       = 12,
                          margin_top    = 6,
                          margin_bottom = 6,
                          margin_start  = 6,
                          margin_end    = 6,
                          width_request = 320 )
        kasten.append( zeile )
        kasten.append( rollen )

        self.popover = Gtk.Popover( child = kasten )
        self.vorlagen_zeigen( )

        return Gtk.MenuButton( label = "Vorlagen", popover = self.popover )

    def logo_knopf( self ) -> Gtk.MenuButton:
        liste = Gtk.ListBox( selection_mode = Gtk.SelectionMode.NONE, width_request = 320 )
        liste.add_css_class( "boxed-list" )
        self.logo_zeilen = { }

        for seite, titel in zip( SEITEN, ( "Vor dem Text", "Hinter dem Text" ) ):
            zeile = Adw.ActionRow( title = titel, subtitle = "Kein Logo", use_markup = False )

            for symbol, hinweis, aktion in ( ( "document-open-symbolic", "Bild wählen",    self.logo_waehlen ),
                                             ( "edit-clear-symbolic",    "Logo entfernen", self.logo_entfernen ) ):
                taste = Gtk.Button( icon_name = symbol, tooltip_text = hinweis, valign = Gtk.Align.CENTER )
                taste.add_css_class( "flat" )
                taste.connect( "clicked", aktion, seite )
                zeile.add_suffix( taste )

            self.logo_zeilen[ seite ] = zeile
            liste.append( zeile )

        self.abstand = Adw.SpinRow.new_with_range( 0, 30, 1 )
        self.abstand.set_title( "Abstand zum Text (mm)" )
        self.abstand.set_value( LOGO_LUFT )
        self.abstand.connect( "notify::value", self.geaendert )
        liste.append( self.abstand )

        self.logo_popover = Gtk.Popover( child = liste )

        return Gtk.MenuButton( label = "Logos", popover = self.logo_popover )

    def logo_setzen( self, seite: str, datei: str ):
        self.logos[ seite ] = datei
        self.logo_zeilen[ seite ].set_subtitle( Path( datei ).name if datei else "Kein Logo" )
        self.geaendert( )

    def logo_entfernen( self, _, seite: str ):
        self.logo_setzen( seite, "" )

    def logo_waehlen( self, _, seite: str ):
        self.logo_popover.popdown( )

        bilder = Gtk.FileFilter( name = "Bilder (PNG, JPG, SVG)" )

        for endung in ( "png", "jpg", "jpeg", "svg" ):
            bilder.add_suffix( endung )

        filterliste = Gio.ListStore.new( Gtk.FileFilter )
        filterliste.append( bilder )

        dialog = Gtk.FileDialog( title = "Logo wählen", filters = filterliste )

        start = logo_ordner( )

        if( start.is_dir( ) ):
            dialog.set_initial_folder( Gio.File.new_for_path( str( start ) ) )

        def gewaehlt( dialog, ergebnis ):
            try:
                datei = Path( dialog.open_finish( ergebnis ).get_path( ) )
            except GLib.Error:
                return      # Abgebrochen

            merke_logo_ordner( datei.parent )

            # Innerhalb des Programmordners relativ merken, dann bleibt er verschiebbar
            if( datei.is_relative_to( ORDNER ) ):
                datei = datei.relative_to( ORDNER )

            self.logo_setzen( seite, str( datei ) )

        dialog.open( self, None, gewaehlt )

    def melden( self, meldung: str ):
        self.meldungen.add_toast( Adw.Toast( title = meldung, use_markup = False ) )

    def vorlagen_zeigen( self ):
        self.vorlagen.remove_all( )

        try:
            namen = sorted( lade_vorlagen( ), key = str.casefold )
        except Fehler as fehler:
            self.vorlagen.append( Adw.ActionRow( title = str( fehler ), use_markup = False ) )
            return

        for name in namen:
            zeile = Adw.ActionRow( title = name, use_markup = False, activatable = True )
            zeile.connect( "activated", self.vorlage_laden, name )

            weg = Gtk.Button( icon_name    = "user-trash-symbolic",
                              tooltip_text = "Vorlage löschen",
                              valign       = Gtk.Align.CENTER )
            weg.add_css_class( "flat" )
            weg.connect( "clicked", self.vorlage_loeschen, name )

            zeile.add_suffix( weg )
            self.vorlagen.append( zeile )

    def name_geaendert( self, *_ ):
        name = self.name.get_text( ).strip( )

        try:
            vorhanden = name in lade_vorlagen( )
        except Fehler:
            vorhanden = False

        self.sichern.set_sensitive( bool( name ) )
        self.sichern.set_label( "Überschreiben" if vorhanden else "Speichern" )

    def vorlage_speichern( self, *_ ):
        name   = self.name.get_text( ).strip( )
        zeilen = self.zeilen( )

        if( not name ):
            return

        if( not zeilen or len( zeilen ) > MAX_ZEILEN ):
            self.popover.popdown( )
            self.melden( f"Zum Speichern braucht es 1 bis {MAX_ZEILEN} Zeilen Text." )
            return

        try:
            daten         = lade_vorlagen( )
            daten[ name ] = { "text"      : "\n".join( zeilen ),
                              "schrift"   : self.schrift.get_selected_item( ).get_string( ),
                              "fett"      : self.fett.get_active( ),
                              "automatik" : self.auto.get_active( ),
                              "groesse"   : int( self.groesse.get_value( ) ),
                              "band"      : BAENDER[ self.breite.get_selected( ) ][ 0 ],
                              "anzahl"    : int( self.anzahl.get_value( ) ),
                              "marke"     : self.marke.get_active( ),
                              "kette"     : self.kette.get_active( ),
                              "rand"      : int( self.rand.get_value( ) ),
                              "logos"     : dict( self.logos ),
                              "abstand"   : int( self.abstand.get_value( ) ) }
            speichere_vorlagen( daten )
            meldung = f"Vorlage „{name}“ gespeichert"
        except Fehler as fehler:
            meldung = str( fehler )

        self.name_geaendert( )
        self.vorlagen_zeigen( )
        self.popover.popdown( )
        self.melden( meldung )

    def vorlage_laden( self, _, name: str ):
        self.popover.popdown( )

        try:
            v = lade_vorlagen( )[ name ]

            self.text.get_buffer( ).set_text( v[ "text" ] )
            self.fett.set_active( v[ "fett" ] )
            self.auto.set_active( v[ "automatik" ] )

            if( not v[ "automatik" ] ):
                self.groesse.set_value( v[ "groesse" ] )

            self.anzahl.set_value( v[ "anzahl" ] )
            self.marke.set_active( v[ "marke" ] )
            self.kette.set_active( v[ "kette" ] )
            self.rand.set_value( v.get( "rand", 0 ) )
            self.abstand.set_value( v.get( "abstand", LOGO_LUFT ) )

            for seite in SEITEN:
                self.logo_setzen( seite, v.get( "logos", { } ).get( seite, "" ) )
            schrift, band = v[ "schrift" ], v[ "band" ]
        except( Fehler, KeyError, TypeError ):
            self.melden( f"Vorlage „{name}“ konnte nicht geladen werden." )
            return

        self.name.set_text( name )

        familien = [ e.get_string( ) for e in self.schrift.get_model( ) ]

        if( schrift in familien ):
            self.schrift.set_selected( familien.index( schrift ) )
        else:
            self.melden( f"Schrift „{schrift}“ fehlt auf diesem Rechner." )

        # Ein eingelegtes Band geht vor, sonst gilt das gespeicherte
        baender = [ b[ 0 ] for b in BAENDER ]

        if( not self.band_erkannt and band in baender ):
            self.breite.set_selected( baender.index( band ) )
        elif( band != BAENDER[ self.breite.get_selected( ) ][ 0 ] ):
            self.melden( f"Vorlage wurde für {band}-Band gespeichert." )

    def vorlage_loeschen( self, _, name: str ):
        self.popover.popdown( )

        frage = Adw.AlertDialog( heading = "Vorlage löschen?",
                                 body    = f"„{name}“ wird dauerhaft gelöscht." )
        frage.add_response( "abbrechen", "Abbrechen" )
        frage.add_response( "loeschen", "Löschen" )
        frage.set_response_appearance( "loeschen", Adw.ResponseAppearance.DESTRUCTIVE )

        def antwort( _, wahl: str ):
            if( wahl != "loeschen" ):
                return

            try:
                daten = lade_vorlagen( )
                daten.pop( name, None )
                speichere_vorlagen( daten )
            except Fehler as fehler:
                self.melden( str( fehler ) )

            self.name_geaendert( )
            self.vorlagen_zeigen( )

        frage.connect( "response", antwort )
        frage.present( self )

    def abfragen( self ):
        if( not self.fragt_ab and not self.druckt ):
            self.fragt_ab = True
            threading.Thread( target = lambda: GLib.idle_add( self.status_zeigen, *drucker_status( ) ),
                              daemon = True ).start( )

        return GLib.SOURCE_CONTINUE

    def status_zeigen( self, nr, meldung: str ):
        self.fragt_ab     = False
        self.band_erkannt = nr is not None
        self.status.set_subtitle( meldung )

        # Erkanntes Band hat Vorrang vor der Auswahl von Hand
        self.breite.set_sensitive( not self.band_erkannt )

        if( self.band_erkannt ):
            self.breite.set_selected( nr )

        self.knopf_pruefen( )

        return GLib.SOURCE_REMOVE

    def knopf_pruefen( self ):
        self.knopf.set_sensitive( self.band_erkannt and self.vorschau_ok and not self.druckt )

    def drucken( self, *_ ):
        # Noch ausstehende Eingaben zuerst in die Vorschau übernehmen
        if( self.timer ):
            GLib.source_remove( self.timer )
            self.aktualisieren( )

        if( not self.vorschau_ok ):
            return

        # Eigene Kopie, damit Weitertippen den laufenden Druck nicht ändert
        bild = Path( self.ordner.name ) / "druck.png"
        shutil.copyfile( Path( self.ordner.name ) / "vorschau.png", bild )

        optionen = ( int( self.anzahl.get_value( ) ), self.marke.get_active( ), self.kette.get_active( ) )

        self.druckt = True
        self.knopf_pruefen( )

        def arbeit( ):
            try:
                drucke( bild, *optionen )
                meldung = "Etikett gedruckt"
            except Fehler as fehler:
                meldung = f"Drucken fehlgeschlagen: {fehler}"

            GLib.idle_add( self.gedruckt, meldung )

        threading.Thread( target = arbeit, daemon = True ).start( )

    def gedruckt( self, meldung: str ):
        self.druckt = False
        self.meldungen.add_toast( Adw.Toast( title = meldung, use_markup = False ) )
        self.knopf_pruefen( )

        return GLib.SOURCE_REMOVE

    def geaendert( self, *_ ):
        # Kurz warten, damit nicht bei jedem Tastendruck neu erzeugt wird
        if( self.timer ):
            GLib.source_remove( self.timer )

        self.timer = GLib.timeout_add( 250, self.aktualisieren )

    def auto_geschaltet( self, *_ ):
        automatisch = self.auto.get_active( )
        self.groesse.set_sensitive( not automatisch )

        # Von Hand bei der zuletzt automatisch gewählten Größe weitermachen
        if( not automatisch ):
            self.groesse.set_value( self.auto_groesse )

        self.geaendert( )

    def zeilen( self ) -> list:
        puffer = self.text.get_buffer( )
        inhalt = puffer.get_text( puffer.get_start_iter( ), puffer.get_end_iter( ), False )

        return inhalt.rstrip( ).split( "\n" ) if inhalt.strip( ) else [ ]

    def aktualisieren( self ):
        self.timer = 0
        zeilen     = self.zeilen( )

        _, hoehe, mm = BAENDER[ self.breite.get_selected( ) ]

        if( not zeilen ):
            self.leeren( "Gib unten einen Text ein." )
        elif( len( zeilen ) > MAX_ZEILEN ):
            self.leeren( f"Zu viele Zeilen – höchstens {MAX_ZEILEN} sind möglich." )
        else:
            ziel = Path( self.ordner.name ) / "vorschau.png"
            ziel.unlink( missing_ok = True )

            try:
                automatisch = self.auto.get_active( )
                groesse     = erzeuge_bild( zeilen, hoehe, ziel,
                                            self.schrift.get_selected_item( ).get_string( ),
                                            self.fett.get_active( ),
                                            0 if automatisch else int( self.groesse.get_value( ) ),
                                            int( self.rand.get_value( ) ),
                                            tuple( self.logos[ seite ] for seite in SEITEN ),
                                            int( self.abstand.get_value( ) ) )

                if( automatisch ):
                    self.auto_groesse = groesse
                    self.groesse.set_value( groesse )

                self.anzeigen( ziel, hoehe, mm )
            except( Fehler, GLib.Error ) as fehler:
                self.leeren( str( fehler ) )

        return GLib.SOURCE_REMOVE

    def anzeigen( self, datei: Path, hoehe: int, mm: float ):
        pixel  = GdkPixbuf.Pixbuf.new_from_file( str( datei ) )
        breite = pixel.get_width( )

        # Lange Etiketten verkleinern, damit sie ganz sichtbar bleiben
        platz = ( self.rollbereich.get_width( ) or 640 ) - 24
        zoom  = max( 0.5, min( ZOOM, platz / breite ) )
        art   = GdkPixbuf.InterpType.NEAREST if zoom == ZOOM else GdkPixbuf.InterpType.BILINEAR
        gross = pixel.scale_simple( round( breite * zoom ), round( pixel.get_height( ) * zoom ), art )

        self.bild.set_paintable( Gdk.Texture.new_for_pixbuf( gross ) )

        # Das Band ist breiter als der bedruckbare Bereich
        rand = max( 0, round( ( mm * DPI / 25.4 - hoehe ) * zoom / 2 ) )
        self.bild.set_margin_top( rand )
        self.bild.set_margin_bottom( rand )
        self.band.set_visible( True )
        self.vorschau_ok = True
        self.knopf_pruefen( )

        laenge = f"{breite * 25.4 / DPI:.0f}"
        self.info.set_label( f"Länge mit Rand: ca. {laenge} mm (ohne Vor- und Nachlauf)" )

    def leeren( self, meldung: str ):
        self.band.set_visible( False )
        self.info.set_label( meldung )
        self.vorschau_ok = False
        self.knopf_pruefen( )


class Anwendung( Adw.Application ):

    def __init__( self ):
        super( ).__init__( application_id = "de.local.PtouchGui" )

    def do_startup( self ):
        Adw.Application.do_startup( self )

        stil = Gtk.CssProvider( )
        stil.load_from_string( CSS )
        Gtk.StyleContext.add_provider_for_display( Gdk.Display.get_default( ),
                                                   stil,
                                                   Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION )

    def do_activate( self ):
        fenster = self.get_active_window( ) or Fenster( self )
        fenster.present( )


if( __name__ == "__main__" ):
    sys.exit( Anwendung( ).run( sys.argv ) )
