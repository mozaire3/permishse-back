"""Fiche PDF d'un permis de travail (reportlab)."""
from io import BytesIO

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

from .models import GAS_LIMITS

BRAND = colors.HexColor("#0f766e")
BRAND_LIGHT = colors.HexColor("#f0fdfa")
INK = colors.HexColor("#18181b")
MUTED = colors.HexColor("#71717a")
LINE = colors.HexColor("#e4e4e7")
RISK_COLORS = {
    "FAIBLE": ("#047857", "#ecfdf5", "Faible"),
    "MOYEN": ("#b45309", "#fffbeb", "Moyen"),
    "ELEVE": ("#c2410c", "#fff7ed", "Élevé"),
    "CRITIQUE": ("#b91c1c", "#fef2f2", "Critique"),
}
GAS_LABELS = {"o2": ("O<sub>2</sub>", "%"), "lie": ("LIE", "%"), "h2s": ("H<sub>2</sub>S", "ppm"), "co": ("CO", "ppm")}
ANSWERS = {"OUI": "Oui", "NON": "Non", "NA": "N.A."}

ss = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=ss["Title"], fontName="Helvetica-Bold", fontSize=18, leading=22,
                    textColor=INK, alignment=0, spaceAfter=0)
H2 = ParagraphStyle("H2", fontName="Helvetica-Bold", fontSize=11.5, leading=14, textColor=BRAND,
                    spaceBefore=10, spaceAfter=5)
BODY = ParagraphStyle("Body", fontName="Helvetica", fontSize=9, leading=12, textColor=INK)
SMALL = ParagraphStyle("Small", parent=BODY, fontSize=8, leading=10, textColor=MUTED)
LABEL = ParagraphStyle("Label", parent=BODY, textColor=MUTED)
RIGHT = ParagraphStyle("Right", parent=SMALL, alignment=TA_RIGHT)


def fmt(dt):
    return timezone.localtime(dt).strftime("%d/%m/%Y %H:%M") if dt else "—"


def p(text, style=BODY):
    return Paragraph(str(text or "—").replace("\n", "<br/>"), style)


def chip(level):
    fg, bg, label = RISK_COLORS.get(level, RISK_COLORS["FAIBLE"])
    t = Table([[Paragraph(f'<font color="{fg}"><b>{label}</b></font>', SMALL)]], colWidths=[18 * mm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(bg)),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    return t


def boxed(rows, widths, header=False, zebra=False):
    t = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
    style = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), BRAND_LIGHT)]
    t.setStyle(TableStyle(style))
    return t


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(18 * mm, 10 * mm, f"ElectroPermit · {doc.permit_number} · généré le {fmt(timezone.now())}")
    canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
    canvas.setStrokeColor(BRAND)
    canvas.setLineWidth(3)
    canvas.line(0, A4[1] - 1.5, A4[0], A4[1] - 1.5)
    canvas.restoreState()


def build_permit_pdf(permit):
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=18 * mm,
                            title=f"Permis {permit.number}", author="ElectroPermit")
    doc.permit_number = permit.number
    W = A4[0] - 36 * mm
    story = []

    # En-tête
    head = Table([[
        [Paragraph('<font color="#0f766e"><b>ElectroPermit</b></font> · Permis de travail', SMALL),
         Spacer(1, 3), Paragraph(permit.activity.name, H1)],
        [Paragraph(f"<b>{permit.number}</b>", RIGHT), Spacer(1, 3),
         Paragraph(permit.get_status_display(), RIGHT), Spacer(1, 3), chip(permit.risk_level)],
    ]], colWidths=[W * 0.7, W * 0.3])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                              ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story += [head, Spacer(1, 8)]

    # Alertes
    alerts = []
    if permit.failed_checks:
        alerts.append("Contrôles « Non » : " + ", ".join(permit.failed_checks))
    if permit.gas_alerts:
        alerts.append("Atmosphère hors limite : " + ", ".join(GAS_LABELS[k][0] for k in permit.gas_alerts))
    if alerts:
        a = Table([[Paragraph("<b>Points signalés</b><br/>" + "<br/>".join(alerts),
                              ParagraphStyle("al", parent=BODY, textColor=colors.HexColor("#991b1b")))]], colWidths=[W])
        a.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fef2f2")),
                               ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#fecaca")),
                               ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        story += [a, Spacer(1, 4)]

    # Informations générales (2 colonnes)
    info = [
        ("Chantier", permit.site.name), ("Site", permit.zone.name if permit.zone else "—"), ("Localisation", permit.location),
        ("Position GPS", f"{permit.gps_lat}, {permit.gps_lng} (± {permit.gps_accuracy or '?'} m)" if permit.gps_lat else "Non relevée"),
        ("Superviseur HSE", permit.supervisor.display_name), ("Responsable des travaux", permit.works_manager),
        ("Entreprise", permit.company.name if permit.company else "—"), ("Effectif", permit.headcount),
        ("Début", fmt(permit.start_at)), ("Fin prévue", fmt(permit.end_at)),
    ]
    extra_labels = {f["key"]: f["label"] for f in permit.activity.extra_fields}
    info += [(extra_labels.get(k, k), v) for k, v in (permit.extra_data or {}).items() if v not in ("", None)]
    rows = []
    for i in range(0, len(info), 2):
        pair = info[i:i + 2] + [("", "")] * (2 - len(info[i:i + 2]))
        rows.append([p(pair[0][0], LABEL), p(pair[0][1]), p(pair[1][0], LABEL), p(pair[1][1])])
    story += [Paragraph("Informations générales", H2), boxed(rows, [W * .17, W * .33, W * .2, W * .3])]
    story += [Spacer(1, 4), boxed([[p("Matériels", LABEL), p(permit.materials)],
                                   [p("Description", LABEL), p(permit.description)]], [W * .17, W * .83])]

    # Analyse de risques
    rrows = [[p("<b>Danger</b>"), p("<b>Risque</b>"), p("<b>G×P</b>"), p("<b>Niveau</b>"), p("<b>Mesures de prévention</b>")]]
    for r in permit.risks.all():
        rrows.append([p(r.danger), p(r.risque), p(f"{r.g}×{r.p} = {r.g * r.p}"), chip(r.level), p(r.mesures)])
    story += [Paragraph("Analyse de risques", H2),
              boxed(rrows, [W * .2, W * .17, W * .12, W * .13, W * .38], header=True)]

    # Contrôles + gaz
    if permit.checks:
        crows = [[p("<b>Contrôle avant travaux</b>"), p("<b>Réponse</b>")]]
        for c in permit.checks:
            ans = ANSWERS.get(c.get("answer"), "—")
            color = "#b91c1c" if c.get("answer") == "NON" else "#047857" if c.get("answer") == "OUI" else "#71717a"
            crows.append([p(c["label"]), Paragraph(f'<font color="{color}"><b>{ans}</b></font>', BODY)])
        story += [KeepTogether([Paragraph("Contrôles avant travaux", H2), boxed(crows, [W * .8, W * .2], header=True)])]
    if any(v not in ("", None) for v in (permit.gas or {}).values()):
        grow_h, grow_v = [], []
        for k, (label, unit) in GAS_LABELS.items():
            v = permit.gas.get(k)
            lo, hi = GAS_LIMITS[k]
            limit = f"{lo}–{hi}" if lo is not None else f"< {hi}"
            bad = k in permit.gas_alerts
            grow_h.append(p(f"<b>{label}</b> ({unit}) · limite {limit}", SMALL))
            grow_v.append(Paragraph(f'<font color="{"#b91c1c" if bad else "#18181b"}"><b>{v if v not in ("", None) else "—"}</b></font>',
                                    ParagraphStyle("g", parent=BODY, fontSize=12, leading=15)))
        story += [KeepTogether([Paragraph("Mesure d'atmosphère", H2), boxed([grow_h, grow_v], [W / 4] * 4)])]

    # EPI et observations
    story += [Paragraph("Équipements de protection individuelle", H2), p(", ".join(permit.ppe) or "Aucun")]
    if permit.observations:
        story += [Paragraph("Observations", H2), p(permit.observations)]

    # Photos (vignettes, 4 par ligne)
    photos = [ph for ph in permit.photos.all() if ph.image]
    if photos:
        cells = []
        for ph in photos:
            try:
                with ph.image.open("rb") as fh:
                    img = Image(BytesIO(fh.read()))
                ratio = img.imageHeight / float(img.imageWidth)
                w = W / 4 - 6
                img.drawWidth, img.drawHeight = w, min(w * ratio, w)
                cells.append(img)
            except Exception:  # noqa: BLE001 — une photo illisible ne bloque pas le PDF
                continue
        if cells:
            grid = [cells[i:i + 4] + [""] * (4 - len(cells[i:i + 4])) for i in range(0, len(cells), 4)]
            t = Table(grid, colWidths=[W / 4] * 4)
            t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
            story += [Paragraph("Photos de la zone", H2), t]

    # Historique
    hrows = [[p("<b>Date</b>"), p("<b>Action</b>"), p("<b>Par</b>"), p("<b>Commentaire</b>")]]
    for e in permit.events.select_related("actor"):
        hrows.append([p(fmt(e.created_at), SMALL), p(e.get_action_display()),
                      p(e.actor.display_name if e.actor else "—", SMALL), p(e.comment or "", SMALL)])
    story += [KeepTogether([Paragraph("Historique", H2), boxed(hrows, [W * .18, W * .22, W * .2, W * .4], header=True)])]

    # Signatures
    sig = Table([[p("<b>Superviseur HSE</b><br/>" + permit.supervisor.display_name, SMALL),
                  p("<b>Responsable des travaux</b><br/>" + permit.works_manager, SMALL),
                  p("<b>Responsable HSE</b>", SMALL),
                  p("<b>Mission de contrôle</b><br/>Visa final", SMALL)],
                 ["", "", "", ""]], colWidths=[W / 4] * 4, rowHeights=[None, 22 * mm])
    sig.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, LINE), ("INNERGRID", (0, 0), (-1, -1), 0.5, LINE),
                             ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [KeepTogether([Paragraph("Signatures", H2), sig])]

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
