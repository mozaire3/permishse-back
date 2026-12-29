"""PDF des fiches d'inspection et de sensibilisation (formulaires docs/*-vierge.pdf)."""
from io import BytesIO

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import (
    BaseDocTemplate, Frame, KeepTogether, PageBreak, PageTemplate, Spacer, Table, TableStyle,
)

from .models import DocumentSettings
from .pdf import (
    BODY, BOLD, CELL_C, CENTER, CHECKED, LABEL, MARGIN, MUTED, NAVY_LIGHT, PORTRAIT_W, SMALL, UNCHECKED, band, bar,
    clean, fmt, grid_style, header, logo, p, sig_cell,
)

DEFAULT_CODES = {"INSPECTION": "HSE-IN-01", "SENSIBILISATION": "HSE-SE-01"}
RED_BG = colors.HexColor("#fde2e2")


class SheetCtx:
    def __init__(self, obj):
        self.settings = DocumentSettings.load()
        org = getattr(obj.author, "organization", None)
        self.org_name = self.settings.company_name or (org.name if org else "")
        self.company = obj.company

    def code(self, key):
        return (self.settings.doc_codes or {}).get(key) or DEFAULT_CODES[key]


def hhmm(t):
    return t.strftime("%H:%M") if t else ""


def common_band(obj, count_label, count, W):
    out = [
        band([("Chantier", obj.site.name), ("Site", obj.zone.name if obj.zone else ""),
              ("Entreprise intervenante", obj.company.name if obj.company else ""),
              ("Superviseur HSE", obj.author.display_name)], W),
        band([("Date", obj.date.strftime("%d/%m/%Y")), ("Heure de début", hhmm(obj.start_time)),
              ("Heure de fin", hhmm(obj.end_time)), (count_label, count)], W),
    ]
    gps = f"{obj.gps_lat}, {obj.gps_lng} (± {obj.gps_accuracy or '?'} m)" if obj.gps_lat else "Non relevée"
    t = Table([[p("LIEU :", LABEL), p(obj.location), p("GPS :", LABEL), p(gps)]],
              colWidths=[14 * mm, W * .55 - 14 * mm, 12 * mm, W * .45 - 12 * mm])
    t.setStyle(grid_style([("BACKGROUND", (0, 0), (0, 0), NAVY_LIGHT), ("BACKGROUND", (2, 0), (2, 0), NAVY_LIGHT)]))
    return out + [t]


def review_block(obj, W):
    """Signature du superviseur HSE + visa du responsable (statut de la fiche)."""
    rows = [[p("NOM ET PRÉNOM", LABEL), p("DATE ET HEURE", LABEL), p("SIGNATURE", LABEL)],
            [p(obj.author.display_name.upper()), p(fmt(obj.signed_at or obj.created_at)),
             sig_cell(obj.signature or False, W / 3 - 8, 12 * mm)]]
    t = Table(rows, colWidths=[W / 3] * 3, rowHeights=[None, 15 * mm])
    t.setStyle(grid_style([("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT)]))
    out = [t]
    if obj.reviewed_by:
        v = Table([[p(f"<b>Visée par le responsable HSE</b> : {clean(obj.reviewed_by.display_name)} · "
                      f"{fmt(obj.reviewed_at)}" + (f"<br/>{clean(obj.review_comment)}" if obj.review_comment else ""),
                      BODY, raw=True)]], colWidths=[W])
        v.setStyle(grid_style([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#ecfdf5"))]))
        out += [Spacer(1, 3), v]
    return out


def make_doc(buf, obj, title):
    doc = BaseDocTemplate(buf, pagesize=A4, title=f"{title} {obj.number}", leftMargin=MARGIN, rightMargin=MARGIN,
                          topMargin=MARGIN, bottomMargin=12 * mm)

    def decor(canvas, d):
        canvas.saveState()
        canvas.setFont("Helvetica", 6.5)
        canvas.setFillColor(MUTED)
        canvas.drawString(MARGIN, 7 * mm, f"Statut : {obj.get_status_display()} · généré le {fmt(timezone.now())}")
        canvas.drawRightString(A4[0] - MARGIN, 7 * mm, f"{obj.number} · Page {d.page}")
        canvas.restoreState()

    doc.addPageTemplates([PageTemplate("p", [Frame(MARGIN, 12 * mm, A4[0] - 2 * MARGIN, A4[1] - MARGIN - 12 * mm,
                                                   leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)],
                                       onPage=decor)])
    return doc


def build_inspection_pdf(obj):
    buf, W, ctx = BytesIO(), PORTRAIT_W, SheetCtx(obj)
    doc = make_doc(buf, obj, "Inspection")
    items = list(obj.items.all())
    story = [header(ctx, W, "Fiche d'inspection", [
        ("N° inspection", obj.number), ("Code doc./Rév.", f"{ctx.code('INSPECTION')} / {ctx.settings.revision}"),
        ("Statut", obj.get_status_display()),
    ], subtitle="<b>Équipements et engins</b>"), Spacer(1, 3)]
    story += common_band(obj, "Nombre d'éléments inspectés", len(items), W)

    story += [Spacer(1, 5), bar(1, "Équipements et engins inspectés", "", W), Spacer(1, 2)]
    data = [[p("N°", CELL_C), p("ÉQUIPEMENT OU ENGIN", LABEL), p("NUMÉRO", LABEL), p("RÉSULTAT", LABEL),
             p("OBSERVATIONS", LABEL)]]
    styles = [("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT)]
    rows = items + [None] * max(0, 12 - len(items))
    for i, it in enumerate(rows, start=1):
        res = it.result if it else ""
        mark = (f"{CHECKED if res == 'CONFORME' else UNCHECKED} Conforme<br/>"
                f"{CHECKED if res == 'NON_CONFORME' else UNCHECKED} Non conforme")
        data.append([p(str(i), CELL_C), p(it.equipment if it else ""), p(it.reference if it else ""),
                     p(mark, SMALL, raw=True), p(it.observations if it else "")])
        if res == "NON_CONFORME":
            styles.append(("BACKGROUND", (3, i), (3, i), RED_BG))
    t = Table(data, colWidths=[9 * mm, W * .3, W * .16, W * .17, W - 9 * mm - W * .63], repeatRows=1,
              rowHeights=[None] + [10 * mm] * len(rows))
    t.setStyle(grid_style(styles))
    story.append(t)
    nc = sum(1 for it in items if it.result == "NON_CONFORME")
    if nc:
        story.append(p(f"<font color='#c0392b'><b>{nc} non-conformité(s) relevée(s).</b></font>", SMALL, raw=True))

    story += [Spacer(1, 5), KeepTogether([bar(2, "Signature du superviseur HSE", "", W), Spacer(1, 2),
                                          *review_block(obj, W)])]

    # Photos des fiches (page 2)
    photos = [(i, it) for i, it in enumerate(items, start=1) if it.photo]
    if photos:
        story += [PageBreak(), bar(3, "Photos des fiches", f"N° inspection : {obj.number}", W), Spacer(1, 4)]
        cells = []
        for i, it in photos:
            img = logo(it.photo, W / 2 - 10 * mm, 75 * mm)
            cells.append([p(f"<b>Ligne n° {i}</b> · Numéro : {clean(it.reference or '—')} · {clean(it.equipment)}",
                            SMALL, raw=True), Spacer(1, 2), img or p("Photo illisible", CENTER)])
        grid = [cells[k:k + 2] + [""] * (2 - len(cells[k:k + 2])) for k in range(0, len(cells), 2)]
        g = Table(grid, colWidths=[W / 2] * 2)
        g.setStyle(grid_style([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (0, 0), (-1, -1), "CENTER")]))
        story.append(g)
    doc.build(story)
    return buf.getvalue()


def build_awareness_pdf(obj):
    buf, W, ctx = BytesIO(), PORTRAIT_W, SheetCtx(obj)
    doc = make_doc(buf, obj, "Sensibilisation")
    people = list(obj.people.all())
    leads = [x for x in people if x.role == "ANIMATEUR"]
    parts = [x for x in people if x.role == "PARTICIPANT"]
    kinds = f"{CHECKED if obj.kind == 'PRESTART' else UNCHECKED} <b>Pré-start meeting</b> &nbsp;&nbsp; " \
            f"{CHECKED if obj.kind == 'QUART_HEURE' else UNCHECKED} <b>Quart d'heure sécurité</b>"
    story = [header(ctx, W, "Sensibilisation", [
        ("N° séance", obj.number), ("Code doc./Rév.", f"{ctx.code('SENSIBILISATION')} / {ctx.settings.revision}"),
        ("Statut", obj.get_status_display()),
    ], subtitle=kinds), Spacer(1, 3)]
    story += common_band(obj, "Nombre de participants", len(parts), W)

    story += [Spacer(1, 5), bar(1, "Thème de la sensibilisation", "", W), Spacer(1, 2)]
    t = Table([[p(obj.theme)]], colWidths=[W], rowHeights=[None])
    t.setStyle(grid_style([("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    story.append(t)

    story += [Spacer(1, 5), bar(2, "Dangers, risques et mesures de prévention", "", W), Spacer(1, 2)]
    risks = list(obj.risks.all())
    data = [[p("N°", CELL_C), p("DANGERS", LABEL), p("RISQUES", LABEL), p("MESURES DE PRÉVENTION", LABEL)]]
    for i, r in enumerate(risks + [None] * max(0, 6 - len(risks)), start=1):
        data.append([p(str(i), CELL_C), p(r.danger if r else ""), p(r.risque if r else ""), p(r.mesures if r else "")])
    t = Table(data, colWidths=[9 * mm, W * .27, W * .27, W - 9 * mm - W * .54], repeatRows=1,
              rowHeights=[None] + [9 * mm] * (len(data) - 1))
    t.setStyle(grid_style([("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT)]))
    story.append(t)

    def two_cols(rows, minimum, head):
        rows = rows + [None] * max(0, minimum - len(rows))
        if len(rows) % 2:
            rows.append(None)
        data = [[p("N°", CELL_C), p(head, LABEL), p("SIGNATURE", LABEL)] * 2]
        for k in range(0, len(rows), 2):
            line = []
            for j, x in enumerate(rows[k:k + 2]):
                label = (x.name + (f", {x.function}" if x.function else "")) if x else ""
                line += [p(str(k + j + 1), CELL_C), p(label), sig_cell(x.signature if x and x.signature else False,
                                                                      W * .17 - 6, 8 * mm)]
            data.append(line)
        t = Table(data, colWidths=[8 * mm, W * .5 - 8 * mm - W * .17, W * .17] * 2, repeatRows=1,
                  rowHeights=[None] + [10 * mm] * (len(data) - 1))
        t.setStyle(grid_style([("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT)]))
        return t

    story += [Spacer(1, 5), KeepTogether([bar(3, "Animateur(s)", "", W), Spacer(1, 2),
                                          two_cols(leads, 2, "NOM ET PRÉNOM")])]
    story += [Spacer(1, 5), bar(4, "Participants", "Émargement", W), Spacer(1, 2),
              two_cols(parts, 20, "NOM ET PRÉNOM, FONCTION")]
    story += [Spacer(1, 5), KeepTogether([bar(5, "Signature du superviseur HSE", "", W), Spacer(1, 2),
                                          *review_block(obj, W)])]
    doc.build(story)
    return buf.getvalue()
