# ============================================================
#  True Circular Buffer  v1.2
#  Tworzy prawdziwe geometrie krzywiste w QGIS (CircularString
#  / CurvePolygon) zamiast aproksymowanych poligonów.
#
#  Wyniki (osobne warstwy):
#   1. KOLA        — okręgi jako CircularString lub CurvePolygon
#   2. CENTROIDY   — symbole środka (okrąg, krzyżyk lub punkt)
#   3. ODSYLACZE   — linie od centroidu do pozycji etykiety
#   4. ETY_POZYCJE — punkty z atrybutem etykiety (dla QGIS labels)
#
#  Placement etykiet:
#   - Automatyczny (algorytm unikania kolizji jak w eksporcie DXF)
#   - Prosty (etykieta przy środku okręgu)
#
#  Umieść w: ~/.local/share/QGIS/QGIS4/profiles/default/processing/scripts/
# ============================================================

from qgis.core import (
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingParameterFeatureSource,
    QgsProcessingParameterNumber,
    QgsProcessingParameterField,
    QgsProcessingParameterEnum,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterCrs,
    QgsProcessingParameterFeatureSink,
    QgsFeature,
    QgsGeometry,
    QgsFields,
    QgsField,
    QgsWkbTypes,
    QgsCoordinateTransform,
    QgsProject,
)
from qgis.PyQt.QtCore import QCoreApplication, QVariant
import math
import re


# ── Opcje ─────────────────────────────────────────────────────────────────────
DIAM_MODES = [
    "Stała wartość",
    "Z pola atrybutu (numeryczne lub tekstowe)",
    "Oblicz z obwodów pni ('+' lub ',')",
]
GEOM_TYPES = [
    "CircularString (linia krzywista — lżejsza)",
    "CurvePolygon (zamknięty okrąg — powierzchnia)",
    "Oba typy (dwie osobne warstwy)",
]
CENTER_SYMBOLS = [
    "Okrąg o stałej średnicy",
    "Okrąg o średnicy zastępczej (z pola / wzoru)",
    "Krzyżyk (dwie linie X)",
    "Punkt (POINT)",
    "Brak",
]
PLACEMENT_MODES = [
    "Prosty — etykieta przy środku okręgu",
    "Automatyczny — unikanie kolizji (jak eksport DXF)",
]


UNITS = ["m (metry)", "cm (centymetry)", "mm (milimetry)"]
UNIT_FACTORS = [1.0, 0.01, 0.001]  # przelicznik na metry

class TrueCircularBuffer(QgsProcessingAlgorithm):

    INPUT          = "INPUT"
    DIAM_MODE      = "DIAM_MODE"
    FIXED_DIAM     = "FIXED_DIAM"
    DIAM_FIELD     = "DIAM_FIELD"
    CTR_DIAM_MODE  = "CTR_DIAM_MODE"
    CTR_FIXED_DIAM = "CTR_FIXED_DIAM"
    CTR_DIAM_FIELD = "CTR_DIAM_FIELD"
    GEOM_TYPE      = "GEOM_TYPE"
    CENTER_SYMBOL  = "CENTER_SYMBOL"
    LABEL_FIELD    = "LABEL_FIELD"
    TEXT_HEIGHT    = "TEXT_HEIGHT"
    TEXT_CHAR_W    = "TEXT_CHAR_W"
    PLACEMENT_MODE = "PLACEMENT_MODE"
    LEADER_MIN     = "LEADER_MIN"
    LEADER_MAX     = "LEADER_MAX"
    MARGIN         = "MARGIN"
    OUTPUT_CRS     = "OUTPUT_CRS"
    OUT_CIRCLES    = "OUT_CIRCLES"
    OUT_CIRCLES_CP = "OUT_CIRCLES_CP"
    OUT_CENTROIDS  = "OUT_CENTROIDS"
    OUT_LEADERS    = "OUT_LEADERS"
    OUT_LABELS     = "OUT_LABELS"

    def name(self):           return "truecircularbuffer_v12"
    def displayName(self):    return "True Circular Buffer v1.2"
    def group(self):          return "True Circular Buffer"
    def groupId(self):        return "truecircularbuffer"
    def createInstance(self): return TrueCircularBuffer()
    def tr(self, s):          return QCoreApplication.translate("Processing", s)

    def shortHelpString(self):
        return (
            "<b>True Circular Buffer v1.2</b><br><br>"
            "Tworzy <b>prawdziwe geometrie krzywiste</b> (CircularString / CurvePolygon) "
            "zamiast aproksymowanych poligonów z buffer().<br><br>"
            "<b>Warstwy wynikowe:</b><ul>"
            "<li><b>Okręgi (CircularString)</b> — linia krzywista Ø korony</li>"
            "<li><b>Okręgi (CurvePolygon)</b> — powierzchnia krzywista Ø korony</li>"
            "<li><b>Centroidy</b> — symbole środka (okrąg, krzyżyk lub punkt)</li>"
            "<li><b>Odsyłacze</b> — linie od centroidu do pozycji etykiety</li>"
            "<li><b>Pozycje etykiet</b> — punkty z atrybutem label (ustaw etykiety QGIS na tej warstwie)</li>"
            "</ul>"
            "<b>Placement etykiet:</b><ul>"
            "<li>Prosty — etykieta przy środku okręgu</li>"
            "<li>Automatyczny — algorytm unikania kolizji (24 kąty × 7 odległości)</li>"
            "</ul>"
        )

    def initAlgorithm(self, config=None):

        self.addParameter(QgsProcessingParameterFeatureSource(
            self.INPUT, self.tr("Warstwa punktowa"),
            [QgsProcessing.TypeVectorPoint],
        ))

        # ── Średnica główna ───────────────────────────────────────────────────
        self.addParameter(QgsProcessingParameterEnum(
            self.DIAM_MODE,
            self.tr("Średnica okręgu — tryb"),
            options=DIAM_MODES, defaultValue=1,
        ))
        self.addParameter(QgsProcessingParameterNumber(
            self.FIXED_DIAM,
            self.tr("Stała średnica [m]"),
            type=QgsProcessingParameterNumber.Double,
            defaultValue=2.0, minValue=0.001, optional=True,
        ))
        self.addParameter(QgsProcessingParameterField(
            self.DIAM_FIELD,
            self.tr("Pole średnicy lub obwodów [m lub cm]"),
            parentLayerParameterName=self.INPUT,
            type=QgsProcessingParameterField.Any, optional=True,
        ))

        # ── Typ geometrii ─────────────────────────────────────────────────────
        self.addParameter(QgsProcessingParameterEnum(
            self.GEOM_TYPE,
            self.tr("Typ geometrii okręgu"),
            options=GEOM_TYPES, defaultValue=2,
        ))

        # ── Symbol środka ─────────────────────────────────────────────────────
        self.addParameter(QgsProcessingParameterEnum(
            self.CENTER_SYMBOL,
            self.tr("Symbol środka"),
            options=CENTER_SYMBOLS, defaultValue=0,
        ))
        self.addParameter(QgsProcessingParameterNumber(
            self.CTR_FIXED_DIAM,
            self.tr("Średnica symbolu środka — stała [m]"),
            type=QgsProcessingParameterNumber.Double,
            defaultValue=0.2, minValue=0.001, optional=True,
        ))
        self.addParameter(QgsProcessingParameterEnum(
            self.CTR_DIAM_MODE,
            self.tr("Średnica symbolu środka — tryb"),
            options=DIAM_MODES, defaultValue=0,
        ))
        self.addParameter(QgsProcessingParameterField(
            self.CTR_DIAM_FIELD,
            self.tr("Pole średnicy / obwodów środka"),
            parentLayerParameterName=self.INPUT,
            type=QgsProcessingParameterField.Any, optional=True,
        ))

        # ── Etykiety i odsyłacze ──────────────────────────────────────────────
        self.addParameter(QgsProcessingParameterField(
            self.LABEL_FIELD,
            self.tr("Pole etykiety (opcjonalne)"),
            parentLayerParameterName=self.INPUT,
            type=QgsProcessingParameterField.Any, optional=True,
        ))
        self.addParameter(QgsProcessingParameterEnum(
            self.PLACEMENT_MODE,
            self.tr("Tryb rozmieszczania etykiet"),
            options=PLACEMENT_MODES, defaultValue=0,
        ))
        self.addParameter(QgsProcessingParameterNumber(
            self.TEXT_HEIGHT,
            self.tr("Wysokość tekstu etykiety [m]  (do obliczenia strefy kolizji)"),
            type=QgsProcessingParameterNumber.Double,
            defaultValue=0.45, minValue=0.01,
        ))
        self.addParameter(QgsProcessingParameterNumber(
            self.TEXT_CHAR_W,
            self.tr("Szerokość znaku [m]"),
            type=QgsProcessingParameterNumber.Double,
            defaultValue=0.27, minValue=0.01,
        ))
        self.addParameter(QgsProcessingParameterNumber(
            self.LEADER_MIN,
            self.tr("Minimalna długość odsyłacza [m]"),
            type=QgsProcessingParameterNumber.Double,
            defaultValue=0.5, minValue=0.0,
        ))
        self.addParameter(QgsProcessingParameterNumber(
            self.LEADER_MAX,
            self.tr("Maksymalna długość odsyłacza [m]  (0 = bez limitu)"),
            type=QgsProcessingParameterNumber.Double,
            defaultValue=0.0, minValue=0.0,
        ))
        self.addParameter(QgsProcessingParameterNumber(
            self.MARGIN,
            self.tr("Margines wokół etykiety [m]"),
            type=QgsProcessingParameterNumber.Double,
            defaultValue=0.1, minValue=0.0,
        ))

        # ── CRS ───────────────────────────────────────────────────────────────
        self.addParameter(QgsProcessingParameterCrs(
            self.OUTPUT_CRS,
            self.tr("Układ współrzędnych wyjścia (domyślnie jak warstwa)"),
            optional=True,
        ))

        # ── Warstwy wyjściowe ─────────────────────────────────────────────────
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.OUT_CIRCLES,
            self.tr("Okręgi — CircularString"),
            type=QgsProcessing.TypeVectorLine,
            optional=True, createByDefault=True,
        ))
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.OUT_CIRCLES_CP,
            self.tr("Okręgi — CurvePolygon"),
            type=QgsProcessing.TypeVectorPolygon,
            optional=True, createByDefault=True,
        ))
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.OUT_CENTROIDS,
            self.tr("Centroidy / symbole środka"),
            type=QgsProcessing.TypeVectorLine,
            optional=True, createByDefault=True,
        ))
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.OUT_LEADERS,
            self.tr("Odsyłacze (linie)"),
            type=QgsProcessing.TypeVectorLine,
            optional=True, createByDefault=True,
        ))
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.OUT_LABELS,
            self.tr("Pozycje etykiet (punkty)"),
            type=QgsProcessing.TypeVectorPoint,
            optional=True, createByDefault=True,
        ))

    # ── Pomocnicze ────────────────────────────────────────────────────────────

    @staticmethod
    def _parse_number(txt):
        txt = str(txt).strip().lstrip("ØøΦφdD \t").replace(",", ".")
        m = re.search(r"-?\d+\.?\d*", txt)
        return float(m.group()) if m else None

    @staticmethod
    def _diam_from_girth(raw, factor=0.01):
        text = str(raw).replace(",", "+")
        parts = [p.strip() for p in text.split("+") if p.strip()]
        values = [v for p in parts
                  for v in [TrueCircularBuffer._parse_number(p)]
                  if v is not None and v > 0]
        if not values:
            return None
        girth_max  = max(values)
        girth_rest = sum(values) - girth_max
        return (1.0 * girth_max + 0.5 * girth_rest) * factor / math.pi

    @staticmethod
    def _circle_wkt_cs(cx, cy, r):
        """CircularString — okrąg jako linia krzywista (2 półłuki)."""
        return (
            f"CIRCULARSTRING("
            f"{cx+r} {cy}, "
            f"{cx} {cy+r}, "
            f"{cx-r} {cy}, "
            f"{cx} {cy-r}, "
            f"{cx+r} {cy})"
        )

    @staticmethod
    def _circle_wkt_cp(cx, cy, r):
        """CurvePolygon — okrąg jako zamknięta powierzchnia krzywista."""
        return (
            f"CURVEPOLYGON(CIRCULARSTRING("
            f"{cx+r} {cy}, "
            f"{cx} {cy+r}, "
            f"{cx-r} {cy}, "
            f"{cx} {cy-r}, "
            f"{cx+r} {cy}))"
        )

    @staticmethod
    def _crosshair_lines(cx, cy, arm):
        """Dwie linie krzyżyka jako MultiLineString."""
        return (
            f"MULTILINESTRING("
            f"({cx-arm} {cy-arm}, {cx+arm} {cy+arm}), "
            f"({cx-arm} {cy+arm}, {cx+arm} {cy-arm}))"
        )

    # ── Placement (unikanie kolizji) ──────────────────────────────────────────

    @staticmethod
    def _text_bbox(tx, ty, label, h, cw, margin):
        w = len(label) * cw
        return (tx - margin, ty - h/2 - margin,
                tx + w + margin, ty + h/2 + margin)

    @staticmethod
    def _rects_overlap(a, b):
        return not (a[2]<b[0] or b[2]<a[0] or a[3]<b[1] or b[3]<a[1])

    @staticmethod
    def _circle_rect_overlap(cx, cy, r, rect):
        nx = max(rect[0], min(cx, rect[2]))
        ny = max(rect[1], min(cy, rect[3]))
        return math.hypot(cx-nx, cy-ny) < r

    @staticmethod
    def _segments_intersect(p1, p2, p3, p4):
        d1x=p2[0]-p1[0]; d1y=p2[1]-p1[1]
        d2x=p4[0]-p3[0]; d2y=p4[1]-p3[1]
        cross=d1x*d2y-d1y*d2x
        if abs(cross)<1e-10: return False
        dx=p3[0]-p1[0]; dy=p3[1]-p1[1]
        t=(dx*d2y-dy*d2x)/cross; u=(dx*d1y-dy*d1x)/cross
        return 0.01<t<0.99 and 0.01<u<0.99

    @staticmethod
    def _line_passes_near(lx, ly, ex, ey, cx, cy, r):
        dx=ex-lx; dy=ey-ly
        t=max(0,min(1,((cx-lx)*dx+(cy-ly)*dy)/(dx*dx+dy*dy+1e-10)))
        return math.hypot(cx-lx-t*dx, cy-ly-t*dy) < r

    def _place_label(self, pt, all_pts, placed_rects, placed_lines,
                     text_h, char_w, margin, dist_min, dist_max):
        cx, cy = pt['cx'], pt['cy']
        r, r_ctr, label = pt['r'], pt['r_ctr'], pt['label']

        ANGLES = [45,135,225,315,30,60,120,150,210,240,300,330,
                  0,90,180,270,22,67,112,157,202,247,292,337]
        d_max = dist_max if dist_max > 0 else 15.0
        step  = max((d_max - dist_min) / 6.0, 0.5)
        DISTS = []
        d = dist_min
        while d <= d_max + 0.001:
            DISTS.append(round(d, 3)); d += step
        if not DISTS:
            DISTS = [dist_min]

        for dist in DISTS:
            for angle_deg in ANGLES:
                rad = math.radians(angle_deg)
                ca, sa = math.cos(rad), math.sin(rad)
                lx = cx + r_ctr * ca; ly = cy + r_ctr * sa
                ex = cx + (r + dist) * ca; ey = cy + (r + dist) * sa
                w  = len(label) * char_w
                tx = ex if ca >= 0 else ex - w
                rect = self._text_bbox(tx, ey, label, text_h, char_w, margin)

                col = any(self._circle_rect_overlap(o['cx'],o['cy'],
                          max(o['r'],o['r_ctr']),rect) for o in all_pts)
                if col: continue
                col = any(self._rects_overlap(rect, pr) for pr in placed_rects)
                if col: continue
                col = any(self._segments_intersect((lx,ly),(ex,ey),l[0],l[1])
                          for l in placed_lines)
                if col: continue
                col = any(self._line_passes_near(lx,ly,ex,ey,
                          o['cx'],o['cy'],o['r_ctr']*3)
                          for o in all_pts if o is not pt)
                if col: continue

                return {
                    'lx': lx, 'ly': ly,
                    'ex': ex, 'ey': ey,
                    'tx': tx + w/2, 'ty': ey,
                    'rect': rect,
                    'angle': angle_deg,
                }
        return None

    # ── Logika główna ─────────────────────────────────────────────────────────

    def processAlgorithm(self, parameters, context, feedback):

        source        = self.parameterAsSource(parameters, self.INPUT, context)
        diam_mode     = self.parameterAsEnum(parameters, self.DIAM_MODE, context)
        fixed_diam    = self.parameterAsDouble(parameters, self.FIXED_DIAM, context)
        diam_field    = self.parameterAsString(parameters, self.DIAM_FIELD, context)
        ctr_diam_mode = self.parameterAsEnum(parameters, self.CTR_DIAM_MODE, context)
        ctr_fixed     = self.parameterAsDouble(parameters, self.CTR_FIXED_DIAM, context)
        ctr_field     = self.parameterAsString(parameters, self.CTR_DIAM_FIELD, context)
        geom_type     = self.parameterAsEnum(parameters, self.GEOM_TYPE, context)
        center_sym    = self.parameterAsEnum(parameters, self.CENTER_SYMBOL, context)
        label_field   = self.parameterAsString(parameters, self.LABEL_FIELD, context)
        placement     = self.parameterAsEnum(parameters, self.PLACEMENT_MODE, context)
        text_h        = self.parameterAsDouble(parameters, self.TEXT_HEIGHT, context)
        char_w        = self.parameterAsDouble(parameters, self.TEXT_CHAR_W, context)
        dist_min      = self.parameterAsDouble(parameters, self.LEADER_MIN, context)
        dist_max      = self.parameterAsDouble(parameters, self.LEADER_MAX, context)
        margin        = self.parameterAsDouble(parameters, self.MARGIN, context)

        dest_crs = self.parameterAsCrs(parameters, self.OUTPUT_CRS, context)
        if not dest_crs.isValid():
            dest_crs = source.sourceCrs()

        transform = None
        if source.sourceCrs() != dest_crs:
            transform = QgsCoordinateTransform(
                source.sourceCrs(), dest_crs, QgsProject.instance())

        # ── Pola atrybutów dla warstw wyjściowych ─────────────────────────────
        base_fields = QgsFields()
        base_fields.append(QgsField("fid_src",  QVariant.Int))
        base_fields.append(QgsField("diameter",  QVariant.Double))
        base_fields.append(QgsField("label",     QVariant.String))

        label_fields = QgsFields()
        label_fields.append(QgsField("fid_src",  QVariant.Int))
        label_fields.append(QgsField("label",    QVariant.String))
        label_fields.append(QgsField("angle",    QVariant.Double))

        # ── Sinki ─────────────────────────────────────────────────────────────
        make_cs = geom_type in (0, 2)
        make_cp = geom_type in (1, 2)

        sink_cs = sink_cp = sink_ctr = sink_ldr = sink_lbl = None
        dest_cs = dest_cp = dest_ctr = dest_ldr = dest_lbl = None

        if make_cs:
            sink_cs, dest_cs = self.parameterAsSink(
                parameters, self.OUT_CIRCLES, context,
                base_fields, QgsWkbTypes.CircularString, dest_crs)
        if make_cp:
            sink_cp, dest_cp = self.parameterAsSink(
                parameters, self.OUT_CIRCLES_CP, context,
                base_fields, QgsWkbTypes.CurvePolygon, dest_crs)
        if center_sym < 4:
            sink_ctr, dest_ctr = self.parameterAsSink(
                parameters, self.OUT_CENTROIDS, context,
                base_fields, QgsWkbTypes.MultiLineString, dest_crs)
        if label_field:
            sink_ldr, dest_ldr = self.parameterAsSink(
                parameters, self.OUT_LEADERS, context,
                base_fields, QgsWkbTypes.LineString, dest_crs)
            sink_lbl, dest_lbl = self.parameterAsSink(
                parameters, self.OUT_LABELS, context,
                label_fields, QgsWkbTypes.Point, dest_crs)

        # ── Wczytaj wszystkie punkty ───────────────────────────────────────────
        all_pts = []
        feats_data = []

        for feat in source.getFeatures():
            geom = feat.geometry()
            if geom is None or geom.isEmpty():
                continue
            if transform:
                geom.transform(transform)
            pt = geom.centroid().asPoint()

            # Główna średnica
            if diam_mode == 0:
                diam = fixed_diam
            elif diam_mode == 1:
                raw = feat[diam_field] if diam_field else None
                diam = self._parse_number(raw) if raw is not None else fixed_diam
                if not diam or diam <= 0: diam = fixed_diam
            else:
                raw = feat[diam_field] if diam_field else None
                diam = self._diam_from_girth(raw) if raw is not None else fixed_diam
                if not diam or diam <= 0: diam = fixed_diam

            # Średnica symbolu środka
            if ctr_diam_mode == 0:
                ctr_diam = ctr_fixed
            elif ctr_diam_mode == 1:
                raw = feat[ctr_field] if ctr_field else None
                ctr_diam = self._parse_number(raw) if raw is not None else ctr_fixed
                if ctr_diam and ctr_diam > 20:
                    feedback.pushWarning(f"ID={feat.id()}: ctr_diam={ctr_diam} wygląda jak [cm], używam stałej.")
                    ctr_diam = ctr_fixed
                if not ctr_diam or ctr_diam <= 0: ctr_diam = ctr_fixed
            else:
                raw = feat[ctr_field] if ctr_field else None
                ctr_diam = self._diam_from_girth(raw) if raw is not None else ctr_fixed
                if not ctr_diam or ctr_diam <= 0: ctr_diam = ctr_fixed

            label = str(feat[label_field]) if label_field and feat[label_field] is not None else ""

            entry = {
                'fid':  feat.id(),
                'cx':   pt.x(), 'cy': pt.y(),
                'r':    diam / 2.0,
                'r_ctr': ctr_diam / 2.0,
                'diam': diam,
                'label': label,
            }
            all_pts.append(entry)
            feats_data.append(entry)

        # ── Placement etykiet ─────────────────────────────────────────────────
        placed_rects = []
        placed_lines = []
        placements   = {}  # fid -> result dict lub None

        if label_field and placement == 1:
            def crowding(pt):
                return sum(1 for o in all_pts if o is not pt and
                           math.hypot(pt['cx']-o['cx'],pt['cy']-o['cy'])
                           < pt['r']+o['r']+2)
            sorted_pts = sorted(all_pts, key=crowding, reverse=True)

            for pt in sorted_pts:
                if feedback.isCanceled(): break
                result = self._place_label(
                    pt, all_pts, placed_rects, placed_lines,
                    text_h, char_w, margin, dist_min, dist_max)
                if result:
                    placed_rects.append(result['rect'])
                    placed_lines.append(((result['lx'],result['ly']),
                                         (result['ex'],result['ey'])))
                    placements[pt['fid']] = result
                else:
                    feedback.pushWarning(
                        f"Nie znaleziono miejsca dla etykiety fid={pt['fid']}")
                    placements[pt['fid']] = None
        elif label_field:
            # Prosty placement — etykieta przy środku
            for pt in all_pts:
                placements[pt['fid']] = {
                    'lx': pt['cx'], 'ly': pt['cy'],
                    'ex': pt['cx'], 'ey': pt['cy'],
                    'tx': pt['cx'], 'ty': pt['cy'],
                    'angle': 0.0,
                    'rect': None,
                }

        # ── Generuj geometrie ─────────────────────────────────────────────────
        total = len(feats_data)
        for i, pt in enumerate(feats_data):
            if feedback.isCanceled(): break
            cx, cy = pt['cx'], pt['cy']
            r, r_ctr = pt['r'], pt['r_ctr']
            attrs = [pt['fid'], pt['diam'], pt['label']]

            # 1. Okrąg CircularString
            if make_cs and sink_cs:
                f = QgsFeature(base_fields)
                f.setAttributes(attrs)
                f.setGeometry(QgsGeometry.fromWkt(self._circle_wkt_cs(cx, cy, r)))
                sink_cs.addFeature(f)

            # 2. Okrąg CurvePolygon
            if make_cp and sink_cp:
                f = QgsFeature(base_fields)
                f.setAttributes(attrs)
                f.setGeometry(QgsGeometry.fromWkt(self._circle_wkt_cp(cx, cy, r)))
                sink_cp.addFeature(f)

            # 3. Symbol środka
            if center_sym < 4 and sink_ctr:
                f = QgsFeature(base_fields)
                f.setAttributes([pt['fid'], r_ctr * 2, pt['label']])
                if center_sym == 0:
                    # Okrąg stały jako CircularString
                    wkt = f"MULTILINESTRING(({cx+r_ctr} {cy}, {cx} {cy+r_ctr}, {cx-r_ctr} {cy}, {cx} {cy-r_ctr}, {cx+r_ctr} {cy}))"
                    f.setGeometry(QgsGeometry.fromWkt(wkt))
                elif center_sym == 1:
                    # Okrąg zastępczy (ten sam r_ctr co obliczony)
                    wkt = f"MULTILINESTRING(({cx+r_ctr} {cy}, {cx} {cy+r_ctr}, {cx-r_ctr} {cy}, {cx} {cy-r_ctr}, {cx+r_ctr} {cy}))"
                    f.setGeometry(QgsGeometry.fromWkt(wkt))
                elif center_sym == 2:
                    # Krzyżyk
                    arm = max(r_ctr * 0.15, 0.05)
                    f.setGeometry(QgsGeometry.fromWkt(
                        self._crosshair_lines(cx, cy, arm)))
                elif center_sym == 3:
                    # Punkt
                    f.setGeometry(QgsGeometry.fromWkt(f"POINT({cx} {cy})"))
                sink_ctr.addFeature(f)

            # 4. Odsyłacz + pozycja etykiety
            if label_field and pt['label'] and pt['fid'] in placements:
                res = placements[pt['fid']]
                if res is None:
                    feedback.setProgress(int((i+1)/total*100))
                    continue

                if sink_ldr:
                    f = QgsFeature(base_fields)
                    f.setAttributes(attrs)
                    # Odsyłacz tylko gdy placement automatyczny i jest offset
                    if placement == 1 and (res['lx'] != cx or res['ly'] != cy):
                        f.setGeometry(QgsGeometry.fromWkt(
                            f"LINESTRING({res['lx']} {res['ly']}, {res['ex']} {res['ey']})"))
                    else:
                        # Prosty: punkt = brak linii (pusty)
                        f.setGeometry(QgsGeometry.fromWkt(f"LINESTRING({cx} {cy}, {cx} {cy})"))
                    sink_ldr.addFeature(f)

                if sink_lbl:
                    f = QgsFeature(label_fields)
                    f.setAttributes([pt['fid'], pt['label'], res.get('angle', 0.0)])
                    f.setGeometry(QgsGeometry.fromWkt(f"POINT({res['tx']} {res['ty']})"))
                    sink_lbl.addFeature(f)

            feedback.setProgress(int((i+1)/total*100))

        result = {}
        if dest_cs:  result[self.OUT_CIRCLES]    = dest_cs
        if dest_cp:  result[self.OUT_CIRCLES_CP] = dest_cp
        if dest_ctr: result[self.OUT_CENTROIDS]  = dest_ctr
        if dest_ldr: result[self.OUT_LEADERS]    = dest_ldr
        if dest_lbl: result[self.OUT_LABELS]     = dest_lbl

        feedback.pushInfo(
            f"✔ Gotowe! Przetworzono {total} obiektów. "
            f"Warstwy: {', '.join(k for k in result)}"
        )
        return result
