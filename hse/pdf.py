"""Permis de travail + analyse de risques au format PDF (reportlab).

La mise en page reprend les formulaires papier (docs/*.pdf) : en-tête avec le logo de
l'entreprise HSE et celui de l'entreprise intervenante, bandeau d'urgence, sections
numérotées, mesures « Requis / Fait / N/A », visas. Le permis est en portrait,
l'analyse de risques en paysage.
"""
from io import BytesIO

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    BaseDocTemplate, Frame, Image, KeepTogether, NextPageTemplate, PageBreak, PageTemplate, Paragraph, Spacer,
    Table, TableStyle,
)

from .models import GAS_LIMITS, DocumentSettings
from .permit_templates import DECISIONS, GENERAL, RISK_LEVELS, SPECIFIC_PERMITS, lifting_ratio, measures_for, template_for

NAVY = colors.HexColor("#1f4e79")
NAVY_LIGHT = colors.HexColor("#eaf1f8")
INK = colors.HexColor("#18181b")
MUTED = colors.HexColor("#6b7280")
LINE = colors.HexColor("#c7d2de")
GREY = colors.HexColor("#f3f4f6")
RED = colors.HexColor("#c0392b")
RISK_COLORS = {
    "FAIBLE": ("#166534", "#dcfce7"),
    "MOYEN": ("#854d0e", "#fef9c3"),
    "ELEVE": ("#9a3412", "#fed7aa"),
    "CRITIQUE": ("#991b1b", "#fecaca"),
}
LEVEL_LABEL = {lv["value"]: lv["label"] for lv in RISK_LEVELS}
ANSWERS = {"REQUIS": "Requis", "FAIT": "Fait", "NA": "N/A", "OUI": "Fait", "NON": "Requis"}
GAS_COLS = [("o2", "O<sub>2</sub> %", "19,5 à 23,5"), ("lie", "LIE %", "&lt; 10"),
            ("h2s", "H<sub>2</sub>S ppm", "&lt;= 5"), ("co", "CO ppm", "&lt;= 20")]

BODY = ParagraphStyle("Body", fontName="Helvetica", fontSize=8, leading=10, textColor=INK)
SMALL = ParagraphStyle("Small", parent=BODY, fontSize=7, leading=8.5, textColor=MUTED)
LABEL = ParagraphStyle("Label", parent=BODY, fontSize=6.5, leading=8, textColor=MUTED)
BOLD = ParagraphStyle("Bold", parent=BODY, fontName="Helvetica-Bold")
TITLE = ParagraphStyle("Title", fontName="Helvetica-Bold", fontSize=15, leading=18, textColor=INK, alignment=TA_CENTER)
CENTER = ParagraphStyle("Center", parent=SMALL, alignment=TA_CENTER)
CELL_C = ParagraphStyle("CellC", parent=BODY, alignment=TA_CENTER)
BAR = ParagraphStyle("Bar", fontName="Helvetica-Bold", fontSize=8.5, leading=10, textColor=colors.white)
BAR_R = ParagraphStyle("BarR", parent=BAR, fontName="Helvetica", fontSize=7, alignment=TA_RIGHT)
WHITE = ParagraphStyle("White", parent=BODY, textColor=colors.white, fontName="Helvetica-Bold")

MARGIN = 12 * mm
PORTRAIT_W = A4[0] - 2 * MARGIN
LANDSCAPE_W = landscape(A4)[0] - 2 * MARGIN

CHECKED = '<font name="ZapfDingbats" color="#1f4e79">n</font>'
UNCHECKED = '<font name="ZapfDingbats" color="#b6bcc6">q</font>'


def clean(text):
    """Caractères absents des polices standard PDF."""
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("₂", "<sub>2</sub>").replace("≤", "&lt;=").replace("≥", "&gt;=").replace("→", "-&gt;")
            .replace("\n", "<br/>"))


def fmt(dt):
    return timezone.localtime(dt).strftime("%d/%m/%Y %H:%M") if dt else ""


def local_dt(value):
    """« 2026-12-29T08:05 » (saisie datetime-local) -> « 29/12/2026 08:05 »."""
    v = str(value or "")
    if len(v) >= 16 and v[4] == "-" and v[10] == "T":
        return f"{v[8:10]}/{v[5:7]}/{v[:4]} {v[11:16]}"
    return v


def p(text, style=BODY, raw=False):
    if text in (None, ""):
        text = ""
    return Paragraph(text if raw else clean(text), style)


def grid_style(extra=()):
    return TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        *extra,
    ])


def logo(field, w=30 * mm, h=16 * mm):
    """Logo réduit à la boîte (w × h), ou boîte vide « Logo »."""
    if field:
        try:
            with field.open("rb") as fh:
                img = Image(BytesIO(fh.read()), width=w, height=h, kind="proportional")
            return img
        except Exception:  # noqa: BLE001 — un logo illisible ne bloque pas le PDF
            pass
    return None


def logo_cell(field, caption, w, h=16 * mm):
    img = logo(field, w - 4, h)
    return img if img else p(caption, CENTER, raw=True)


class Ctx:
    """Données communes aux deux documents."""

    def __init__(self, permit):
        self.permit = permit
        self.settings = DocumentSettings.load()
        org = getattr(permit.supervisor, "organization", None)
        self.org_name = self.settings.company_name or (org.name if org else "")
        self.kind = permit.activity.permit_kind or GENERAL
        self.tpl = template_for(self.kind)
        self.fd = permit.form_data or {}
        self.analysis = permit.analysis or {}
        self.company = permit.company
        from .serializers import permit_signatures
        self.sig = permit_signatures(permit)
        self.drawn = {so.slot: so for so in permit.sign_offs.all()}

    def ink(self, slot, fallback=False):
        """Signature tracée (image) pour l'emplacement, sinon mention électronique si fallback."""
        so = self.drawn.get(slot)
        return so.image if so and so.image else fallback

    def code(self, key):
        codes = self.settings.doc_codes or {}
        default = "HSE-AR-01" if key == "ANALYSE" else template_for(key)["code"]
        return codes.get(key) or default


def header(ctx, width, title, meta):
    """[logo HSE | titre + entreprise | logo intervenante | N° / code / révision / date]."""
    lw, mw = 34 * mm, 52 * mm
    tw = width - 2 * lw - mw
    meta_t = Table([[p(k, LABEL), p(v, BOLD)] for k, v in meta], colWidths=[18 * mm, mw - 18 * mm])
    meta_t.setStyle(grid_style([("BACKGROUND", (0, 0), (0, -1), NAVY_LIGHT)]))
    company_name = ctx.company.name if ctx.company else "Entreprise intervenante"
    t = Table([[
        logo_cell(ctx.settings.logo, "LOGO<br/>ENTREPRISE HSE", lw),
        [p(title.upper(), TITLE, raw=True), Spacer(1, 2), p(ctx.org_name or "Nom de l'entreprise", CENTER)],
        [logo_cell(ctx.company.logo if ctx.company else None, "LOGO<br/>ENTREPRISE INTERVENANTE", lw),
         p(company_name, CENTER)],
        meta_t,
    ]], colWidths=[lw, tw, lw, mw])
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.6, NAVY), ("LINEAFTER", (0, 0), (2, 0), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (0, 0), (2, 0), "CENTER"),
        ("LEFTPADDING", (3, 0), (3, 0), 0), ("RIGHTPADDING", (3, 0), (3, 0), 0),
        ("TOPPADDING", (3, 0), (3, 0), 0), ("BOTTOMPADDING", (3, 0), (3, 0), 0),
    ]))
    return t


def urgency(ctx, width):
    phone = ctx.settings.emergency_phone or "……………"
    text = ctx.tpl["obligation"]
    t = Table([[p(f"URGENCE : APPELEZ LE<br/><font size=11>{clean(phone)}</font>", WHITE, raw=True), p(text)]],
              colWidths=[42 * mm, width - 42 * mm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), RED), ("BOX", (0, 0), (-1, -1), 0.6, RED),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return t


def band(items, width):
    t = Table([[[p(k, LABEL), p(v, BOLD)] for k, v in items]], colWidths=[width / len(items)] * len(items))
    t.setStyle(grid_style([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return t


def bar(num, title, note, width):
    t = Table([[p(f"<b>{num}</b>", ParagraphStyle("n", parent=BAR, alignment=TA_CENTER, textColor=NAVY), raw=True),
                p(title.upper(), BAR), p(note or "", BAR_R)]],
              colWidths=[9 * mm, width * 0.6, width * 0.4 - 9 * mm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY), ("BACKGROUND", (0, 0), (0, 0), colors.white),
        ("BOX", (0, 0), (0, 0), 2, NAVY), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
    ]))
    return t


def checks_grid(options, selected, width, cols=4, other=None, title=None):
    """Cases à cocher sur plusieurs colonnes (+ « Autre : … »)."""
    selected = set(selected or [])
    cells = [p(f"{CHECKED if o in selected else UNCHECKED}&nbsp; {clean(o)}", BODY, raw=True) for o in options]
    if other is not None:
        cells.append(p(f"{CHECKED if other else UNCHECKED}&nbsp; Autre : {clean(other)}", BODY, raw=True))
    rows = [cells[i:i + cols] + [""] * (cols - len(cells[i:i + cols])) for i in range(0, len(cells), cols)]
    out = []
    if title:
        out.append(p(f"<b>{clean(title)}</b>", BODY, raw=True))
    if rows:
        t = Table(rows, colWidths=[width / cols] * cols)
        t.setStyle(TableStyle([("TOPPADDING", (0, 0), (-1, -1), 1.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.2),
                               ("LEFTPADDING", (0, 0), (-1, -1), 3)]))
        out.append(t)
    return out


def fields(pairs, width, cols=2):
    """Grille « libellé : valeur »."""
    cells = [[p(k.upper(), LABEL), p(v)] for k, v in pairs]
    rows = [cells[i:i + cols] + [["", ""]] * (cols - len(cells[i:i + cols])) for i in range(0, len(cells), cols)]
    flat = [[c for cell in row for c in cell] for row in rows]
    lw = 30 * mm
    t = Table(flat, colWidths=[lw, width / cols - lw] * cols)
    t.setStyle(grid_style([("BACKGROUND", (i * 2, 0), (i * 2, -1), NAVY_LIGHT) for i in range(cols)]))
    return t


def sig_cell(signed, w=30 * mm, h=8 * mm):
    """Image de la signature tracée, mention « signé électroniquement », ou case vide."""
    if signed is True:
        return p("<i>Signé électroniquement</i>", SMALL, raw=True)
    if signed:
        img = logo(signed, w, h)
        if img:
            return img
    return p("")


def sign_table(rows, width, head=("Rôle", "Nom (en capitales)", "Société", "Signature", "Date & heure")):
    """Visas : [(rôle, nom, société, signature (image | True | False), date)]."""
    data = [[p(h, LABEL) for h in head]]
    for role, name, company, signed, at in rows:
        mark = sig_cell(signed, width * .17 - 6)
        data.append([p(role, BOLD), p((name or "").upper()), p(company or ""), mark, p(at or "")])
    w = [width * .24, width * .24, width * .18, width * .17, width * .17]
    t = Table(data, colWidths=w, rowHeights=[None] + [11 * mm] * len(rows))
    t.setStyle(grid_style([("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT)]))
    return t


def visa_block(ctx, width):
    v = ctx.sig["visa"]
    org = ctx.org_name
    t = Table([
        [p("ORGANISME", LABEL), p("NOM (EN CAPITALES)", LABEL), p("SIGNATURE", LABEL), p("DATE & HEURE", LABEL)],
        [p(org if v else ""), p((v["name"] if v else "").upper()),
         sig_cell(ctx.ink("visa", True) if v else False, width / 4 - 8, 10 * mm), p(fmt(v["at"]) if v else "")],
    ], colWidths=[width / 4] * 4, rowHeights=[None, 13 * mm])
    t.setStyle(grid_style([("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT)]))
    title = Table([[p("VISA DE LA MISSION DE CONTRÔLE", BAR)]], colWidths=[width])
    title.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), NAVY)]))
    return KeepTogether([title, t])


def measures_table(items, answers, width, title):
    data = [[p("N°", LABEL), p(title.upper(), LABEL), p("REQUIS", CENTER), p("FAIT", CENTER), p("N/A", CENTER)]]
    styles = [("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT)]
    for i, it in enumerate(items, start=1):
        ans = answers.get(it["n"], answers.get(it["label"]))
        ans = {"OUI": "FAIT", "NON": "REQUIS"}.get(ans, ans)
        marks = [CHECKED if ans == k else UNCHECKED for k in ("REQUIS", "FAIT", "NA")]
        data.append([p(str(it["n"]), CELL_C), p(it["label"])] + [p(m, CELL_C, raw=True) for m in marks])
        if ans == "REQUIS":
            styles.append(("BACKGROUND", (2, i), (2, i), colors.HexColor("#fde2e2")))
    t = Table(data, colWidths=[8 * mm, width - 8 * mm - 3 * 13 * mm] + [13 * mm] * 3, repeatRows=1)
    t.setStyle(grid_style(styles))
    return t


def info_pairs(ctx):
    pm = ctx.permit
    gps = f"{pm.gps_lat}, {pm.gps_lng} (± {pm.gps_accuracy or '?'} m)" if pm.gps_lat else "Non relevée"
    return [
        ("Superviseur HSE", pm.supervisor.display_name), ("Responsable des travaux", pm.works_manager),
        ("Entreprise intervenante", pm.company.name if pm.company else ""), ("Effectif mobilisé", pm.headcount),
        ("Localisation précise", pm.location), ("GPS appareil", gps),
    ]


def build_permit(ctx, story):
    pm, tpl, fd, W = ctx.permit, ctx.tpl, ctx.fd, PORTRAIT_W
    story.append(header(ctx, W, tpl["title"], [
        ("N° permis", pm.number), ("Code doc.", ctx.code(ctx.kind)), ("Révision", ctx.settings.revision),
        ("Date", timezone.localtime(pm.created_at).strftime("%d/%m/%Y")),
    ]))
    story.append(Spacer(1, 3))
    if tpl["obligation"]:
        story += [urgency(ctx, W), Spacer(1, 3)]
    story += [band([("Chantier", pm.site.name), ("Site", pm.zone.name if pm.zone else ""),
                    ("Début des travaux", fmt(pm.start_at)), (tpl["validity_label"], fmt(pm.end_at))], W),
              Spacer(1, 5)]

    n = 0

    def section(title, note=""):
        nonlocal n
        n += 1
        story.extend([Spacer(1, 4), bar(n, title, note, W), Spacer(1, 2)])

    # 1. Informations générales
    section("Informations générales", "Étape 1 du formulaire")
    extra = {f["key"]: f["label"] for f in pm.activity.extra_fields}
    pairs = info_pairs(ctx) + [("Matériels utilisés", pm.materials)]
    pairs += [(extra.get(k, k), v) for k, v in (pm.extra_data or {}).items() if v not in ("", None)]
    story.append(fields(pairs, W))
    if tpl["work_types"]:
        story += [Spacer(1, 3)] + checks_grid(tpl["work_types"], fd.get("work_types"), W, cols=4,
                                              other=fd.get("work_type_other", ""),
                                              title=tpl.get("work_types_title", "Type de travail"))
    story += [Spacer(1, 3), fields([("Description des travaux", pm.description)], W, cols=1)]

    # Levage : données de levage
    if "lifting" in tpl["sections"]:
        section("Données de levage")
        lf = fd.get("lifting") or {}
        ratio = lifting_ratio(lf)
        story.append(fields([
            ("Charge max. (t)", lf.get("load", "")), ("Accessoires (t)", lf.get("accessories", "")),
            ("Portée max. (m)", lf.get("reach", "")), ("Capacité à portée (t)", lf.get("capacity", "")),
            ("Taux d'utilisation", f"{ratio} %" if ratio is not None else ""),
            ("Conducteur de l'engin", lf.get("operator", "")),
            ("Superviseur de levage / chef de manœuvre", lf.get("supervisor", "")),
        ], W))

    # Dangers
    section(tpl["dangers_title"], "Cocher tous les risques présents")
    story += checks_grid(tpl["dangers"], fd.get("dangers"), W, cols=4, other=fd.get("danger_other", ""))
    if tpl["specific_permits"]:
        story += [Spacer(1, 3)] + checks_grid(SPECIFIC_PERMITS, fd.get("specific_permits"), W, cols=4,
                                              title="Permis spécifiques associés requis")

    # Protections et documents
    section("Protections et documents" if tpl["epc"] or tpl["documents"] else "Équipements de protection",
            "EPI, EPC et pièces à joindre" if tpl["documents"] else "")
    epi = tpl["epi"] + [e for e in pm.ppe or [] if e not in tpl["epi"]]
    story += checks_grid(epi, pm.ppe, W, cols=4, other=fd.get("epi_other", ""),
                         title="EPI obligatoires")
    if tpl["epc"]:
        story += [Spacer(1, 2)] + checks_grid(tpl["epc"], fd.get("epc"), W, cols=3, other=fd.get("epc_other", ""),
                                              title="EPC obligatoires")
    if tpl["documents"]:
        docs = checks_grid(tpl["documents"], fd.get("documents"), W, cols=4, title="Documents complémentaires")
        if fd.get("documents_permit"):
            docs.append(p(f"Permis de : {fd['documents_permit']}"))
        story += [Spacer(1, 2)] + docs
    if tpl["conditions"]:
        cond = fd.get("conditions") or {}
        rows = []
        for c in tpl["conditions"]:
            v = cond.get(c["key"])
            txt = f"{clean(c['label'])} &nbsp; {CHECKED if v == 'OUI' else UNCHECKED} Oui &nbsp; {CHECKED if v == 'NON' else UNCHECKED} Non"
            if c.get("detail") and cond.get(f"{c['key']}_detail"):
                txt += f" &nbsp; · {clean(c['detail'])} : <b>{clean(cond[c['key'] + '_detail'])}</b>"
            rows.append([p(txt, BODY, raw=True)])
        t = Table(rows, colWidths=[W])
        t.setStyle(TableStyle([("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]))
        story += [Spacer(1, 2), t]
    if "detector" in tpl["sections"]:
        story += [Spacer(1, 2), fields([("N° de série du détecteur", fd.get("detector_serial", ""))], W, cols=1)]
    label = "Précautions / mesures complémentaires" if tpl["precautions"] else "Conditions particulières"
    story += [Spacer(1, 3), fields([(label, fd.get("special_conditions", ""))], W, cols=1)]

    # Demande
    section("Demande", "Demandeur du permis")
    d = ctx.sig["demande"]
    story.append(sign_table([("Demandé par", d["name"], ctx.org_name, ctx.ink("demande", True), fmt(d["at"]))], W))

    # Mesures de prévention
    items = measures_for(ctx.kind, pm.activity.checks)
    answers = {}
    for c in pm.checks or []:
        answers[c.get("n") or c.get("label")] = c.get("answer")
        answers[c.get("label")] = c.get("answer")
    if items:
        phases = tpl["phases"] or [{"key": "avant", "title": "Contrôles avant travaux"}]
        section(phases[0]["title"], "À vérifier avant toute approbation")
        for i, ph in enumerate(phases):
            ph_items = [it for it in items if it["phase"] == ph["key"]]
            if i and ph_items:
                story.append(Spacer(1, 3))
            if ph_items:
                story.append(measures_table(ph_items, answers, W, ph["title"] if i else "Mesure"))
        if "fire_watch" in tpl["sections"]:
            fw = fd.get("fire_watch") or {}
            story += [Spacer(1, 3), fields([
                ("Surveillant d'incendie", fw.get("name", "")), ("Fin des travaux à chaud", local_dt(fw.get("end_hot"))),
                ("Fin de surveillance", local_dt(fw.get("end_watch"))),
            ], W, cols=3)]
        if ctx.permit.failed_checks:
            story.append(p(f"<font color='#c0392b'><b>{len(pm.failed_checks)} mesure(s) restée(s) « Requis » : "
                           "signalée(s) au responsable.</b></font>", SMALL, raw=True))

    # Atmosphère
    atmos = [r for r in fd.get("atmosphere") or [] if isinstance(r, dict)]
    if not atmos and any(v not in ("", None) for v in (pm.gas or {}).values()):
        atmos = [{**pm.gas, "at": timezone.localtime(pm.created_at).strftime("%Y-%m-%dT%H:%M"),
                  "name": pm.supervisor.display_name}]
    if "atmosphere" in tpl["sections"] or pm.activity.requires_gas or atmos:
        section("Mesures d'atmosphère", "Hors seuil : ne pas entrer, évacuer immédiatement")
        data = [[p("DATE & HEURE", LABEL)] + [p(f"{lab}<br/><font size=6>{lim}</font>", CENTER, raw=True)
                                             for _, lab, lim in GAS_COLS] +
                [p("NOM", LABEL), p("SIGNATURE DU SURVEILLANT", LABEL)]]
        styles = [("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT)]
        from .models import gas_out
        for ri, r in enumerate(atmos or [{}] * 3, start=1):
            row = [p(local_dt(r.get("at", "")))]
            for ci, (k, _, _) in enumerate(GAS_COLS, start=1):
                row.append(p(r.get(k, ""), CELL_C))
                if gas_out(k, r.get(k)):
                    styles.append(("BACKGROUND", (ci, ri), (ci, ri), colors.HexColor("#fecaca")))
            row += [p(r.get("name", "")), p("")]
            data.append(row)
        t = Table(data, colWidths=[W * .17] + [W * .11] * 4 + [W * .19, W * .2],
                  rowHeights=[None] + [7 * mm] * (len(data) - 1))
        t.setStyle(grid_style(styles))
        story.append(t)

    if "register" in tpl["sections"]:
        section("Registre des entrées / sorties", "30 minutes maximum par entrée")
        reg = [r for r in fd.get("register") or [] if isinstance(r, dict)] or [{}] * 3
        data = [[p(h, LABEL) for h in ("NOM DE L'INTERVENANT", "ENTRÉE", "SORTIE", "NOM DU SURVEILLANT", "SIGNATURE")]]
        data += [[p(r.get("name", "")), p(r.get("entry", "")), p(r.get("exit", "")), p(r.get("watcher", "")), p("")]
                 for r in reg]
        t = Table(data, colWidths=[W * .28, W * .14, W * .14, W * .26, W * .18],
                  rowHeights=[None] + [7 * mm] * (len(data) - 1))
        t.setStyle(grid_style([("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT)]))
        story.append(t)

    # Approbation
    section("Approbation", "Cases grisées réservées à l'approbateur")
    a = ctx.sig["approbation"]
    story.append(sign_table([
        ("Superviseur HSE (avant l'activité)", pm.supervisor.display_name, ctx.org_name, ctx.ink("demande", True),
         fmt(pm.created_at)),
        ("Responsable HSE / approbateur", a["name"] if a else "", ctx.org_name if a else "",
         ctx.ink("approbation", True) if a else False, fmt(a["at"]) if a else ""),
    ], W))

    # Acceptation
    section("Déclaration d'acceptation", "J'ai pris connaissance du permis et des mesures")
    company = pm.company.name if pm.company else ""
    def signed_at(slot):
        so = ctx.drawn.get(slot)
        return fmt(so.signed_at) if so else ""

    rows = [("Demandeur / chef de chantier", pm.works_manager, company, ctx.ink("demandeur"), signed_at("demandeur"))]
    execs = [e for e in fd.get("executants") or [] if isinstance(e, dict) and e.get("name")]
    for i in range(max(len(execs), 4 if ctx.kind != GENERAL else 0)):
        e = execs[i] if i < len(execs) else {}
        slot = f"executant-{e.get('key')}"
        rows.append((f"Exécutant {i + 1}", e.get("name", ""), e.get("company", company if e else ""),
                     ctx.ink(slot) if e else False, signed_at(slot) if e else ""))
    story.append(sign_table(rows, W))

    # Fermeture
    section("Fin des travaux et clôture" if ctx.kind == GENERAL else "Fermeture du permis")
    cl = fd.get("closure") or {}
    if tpl["closure_checks"]:
        story += checks_grid(tpl["closure_checks"], cl.get("checks"), W, cols=3)
        st = cl.get("status")
        story.append(p(
            f"Statut des travaux : {CHECKED if st == 'TERMINES' else UNCHECKED} Terminés &nbsp; "
            f"{CHECKED if st == 'SUSPENDUS' else UNCHECKED} Suspendus &nbsp; "
            f"{CHECKED if st == 'AUTRE' else UNCHECKED} Autre {clean(cl.get('note', '')) if st == 'AUTRE' else ''}",
            BODY, raw=True))
        story.append(Spacer(1, 2))
    f, c = ctx.sig["fin"], ctx.sig["cloture"]
    story.append(sign_table([
        ("Fin confirmée par (superviseur)", f["name"] if f else "", ctx.org_name if f else "",
         ctx.ink("fin", True) if f else False, fmt(f["at"]) if f else ""),
        ("Permis clôturé par (responsable HSE)", c["name"] if c else "", ctx.org_name if c else "",
         ctx.ink("cloture", True) if c else False, fmt(c["at"]) if c else ""),
    ], W))

    story += [Spacer(1, 4), fields([("Observations", pm.observations)], W, cols=1), Spacer(1, 4), visa_block(ctx, W)]
    story.append(p("Exemplaire 1 : affiché sur la zone · Exemplaire 2 : archivé HSE", CENTER))


def build_analysis(ctx, story):
    pm, W = ctx.permit, LANDSCAPE_W
    story.append(header(ctx, W, "Analyse de risques", [
        ("N° analyse", pm.analysis_number), ("Permis associé", pm.number),
        ("Code doc./Rév.", f"{ctx.code('ANALYSE')} / {ctx.settings.revision}"),
        ("Date", timezone.localtime(pm.created_at).strftime("%d/%m/%Y")),
    ]))
    story += [Spacer(1, 3), band([
        ("Chantier", pm.site.name), ("Site", pm.zone.name if pm.zone else ""),
        ("Entreprise intervenante", pm.company.name if pm.company else ""),
        ("Début des travaux", fmt(pm.start_at)), ("Fin prévue", fmt(pm.end_at)),
    ], W), Spacer(1, 4)]

    story += [bar(1, "Informations générales", "Mêmes champs que le permis de travail", W), Spacer(1, 2),
              fields(info_pairs(ctx) + [("Activité", pm.activity.name), ("Matériels", pm.materials),
                                        ("Description des travaux", pm.description)], W, cols=3)]

    # Barème
    story += [Spacer(1, 4), bar(2, "Niveaux de risque", "Un seul niveau par risque, évalué avant la mise en place des mesures", W),
              Spacer(1, 2)]
    cells = [[p(f"<b>{lv['label']}</b><br/>{clean(lv['text'])}", BODY, raw=True) for lv in RISK_LEVELS]]
    t = Table(cells, colWidths=[W / 4] * 4)
    t.setStyle(grid_style([("BACKGROUND", (i, 0), (i, 0), colors.HexColor(RISK_COLORS[lv["value"]][1]))
                           for i, lv in enumerate(RISK_LEVELS)]))
    story.append(t)
    story.append(p("Gravité (G) et probabilité (P) de 1 à 4 · Niveau = G × P : faible jusqu'à 3, modéré de 4 à 6, "
                   "élevé de 8 à 9, grave à partir de 12.", SMALL))

    # Tableau d'analyse
    story += [Spacer(1, 4), bar(3, "Analyse des risques",
                                "Mesures : S suppression / substitution · T technique / collective · O organisation · "
                                "E équipement individuel", W), Spacer(1, 2)]
    head = [p("N°", CENTER), p("RISQUE ET CONSÉQUENCES", LABEL), p("G", CENTER), p("P", CENTER)] + \
           [p(lv["label"], CENTER) for lv in RISK_LEVELS] + [p("MESURES DE PRÉVENTION", LABEL), p("S T O E", CENTER)]
    data, styles = [head], [("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT)]
    levels = [lv["value"] for lv in RISK_LEVELS]
    risks = list(pm.risks.all())
    for i, r in enumerate(risks, start=1):
        lvl = r.level
        row = [p(str(i), CELL_C), p(f"<b>{clean(r.danger)}</b><br/>{clean(r.risque)}", BODY, raw=True),
               p(str(r.g), CELL_C), p(str(r.p), CELL_C)]
        for j, lv in enumerate(levels):
            row.append(p(f"<b>X</b>" if lv == lvl else "", CELL_C, raw=True))
            if lv == lvl:
                styles.append(("BACKGROUND", (4 + j, i), (4 + j, i), colors.HexColor(RISK_COLORS[lv][1])))
        row += [p(r.mesures), p(" ".join(r.codes or []), CELL_C)]
        data.append(row)
    cw = [8 * mm, W * .27, 8 * mm, 8 * mm] + [15 * mm] * 4
    cw += [W - sum(cw) - 18 * mm, 18 * mm]
    t = Table(data, colWidths=cw, repeatRows=1)
    t.setStyle(grid_style(styles + [("VALIGN", (0, 1), (-1, -1), "TOP")]))
    story.append(t)

    # Conclusion
    an = ctx.analysis
    decision = an.get("decision") or ""
    lvl = pm.risk_level
    fg, bg = RISK_COLORS.get(lvl, RISK_COLORS["FAIBLE"])
    concl = [
        [p("NIVEAU LE PLUS ÉLEVÉ", LABEL),
         p(f"<font color='{fg}'><b>{LEVEL_LABEL.get(lvl, lvl)}</b></font>", BODY, raw=True)],
        [p("DÉCISION", LABEL), p(" &nbsp; ".join(f"{CHECKED if decision == v else UNCHECKED} {clean(l)}"
                                                 for v, l in DECISIONS), BODY, raw=True)],
        [p("PERMIS SPÉCIFIQUES ASSOCIÉS", LABEL), p(" &nbsp; ".join(
            f"{CHECKED if s in (ctx.fd.get('specific_permits') or []) else UNCHECKED} {clean(s)}"
            for s in SPECIFIC_PERMITS), BODY, raw=True)],
        [p("CONDITIONS PARTICULIÈRES / CONSIGNES D'URGENCE", LABEL), p(an.get("conditions", ""))],
    ]
    t = Table(concl, colWidths=[55 * mm, W - 55 * mm])
    t.setStyle(grid_style([("BACKGROUND", (0, 0), (0, -1), NAVY_LIGHT),
                           ("BACKGROUND", (1, 0), (1, 0), colors.HexColor(bg))]))
    story += [Spacer(1, 4), KeepTogether([
        bar(4, "Conclusion", "Un risque grave interdit le démarrage tant que les mesures ne sont pas en place", W),
        Spacer(1, 2), t])]

    # Équipe informée
    team = [m for m in an.get("team") or [] if isinstance(m, dict) and m.get("name")]
    team += [{}] * max(0, 6 - len(team))
    if len(team) % 2:
        team.append({})
    half = len(team) // 2
    data = [[p(h, LABEL) for h in ("NOM", "FONCTION", "SIGNATURE") * 2]]
    def member_sig(m):
        return sig_cell(ctx.ink(f"team-{m.get('key')}") if m.get("name") else False, W * .13 - 6, 8 * mm)

    for i in range(half):
        a, b = team[i], team[half + i]
        data.append([p(a.get("name", "")), p(a.get("function", "")), member_sig(a),
                     p(b.get("name", "")), p(b.get("function", "")), member_sig(b)])
    t = Table(data, colWidths=[W * .2, W * .17, W * .13] * 2, rowHeights=[None] + [10 * mm] * half)
    t.setStyle(grid_style([("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT)]))
    story += [Spacer(1, 4), KeepTogether([
        bar(5, "Équipe informée", "Émargement avant le démarrage", W), Spacer(1, 2),
        p("Les personnes ci-dessous confirment avoir été informées des risques et des mesures de prévention.", SMALL),
        Spacer(1, 2), t])]
    story += [Spacer(1, 4), visa_block(ctx, W), p("À joindre au permis de travail et à afficher sur la zone", CENTER)]


def build_annexes(ctx, story):
    pm, W = ctx.permit, PORTRAIT_W
    photos = [ph for ph in pm.photos.all() if ph.image]
    cells = []
    for ph in photos:
        img = logo(ph.image, W / 4 - 6, W / 4 - 6)
        if img:
            cells.append(img)
    if cells:
        grid = [cells[i:i + 4] + [""] * (4 - len(cells[i:i + 4])) for i in range(0, len(cells), 4)]
        t = Table(grid, colWidths=[W / 4] * 4)
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        story += [bar("A", "Photos de la zone d'intervention", "", W), Spacer(1, 3), t, Spacer(1, 6)]
    rows = [[p("DATE", LABEL), p("ACTION", LABEL), p("PAR", LABEL), p("COMMENTAIRE", LABEL)]]
    for e in pm.events.select_related("actor"):
        rows.append([p(fmt(e.created_at), SMALL), p(e.get_action_display()),
                     p(e.actor.display_name if e.actor else "", SMALL), p(e.comment or "", SMALL)])
    t = Table(rows, colWidths=[W * .17, W * .25, W * .2, W * .38], repeatRows=1)
    t.setStyle(grid_style([("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT)]))
    story += [bar("B", "Historique et échanges", "", W), Spacer(1, 3), t]


def page_decor(canvas, doc):
    canvas.saveState()
    w, h = canvas._pagesize
    canvas.setStrokeColor(NAVY)
    canvas.setLineWidth(3)
    canvas.line(0, h - 1.5, w, h - 1.5)
    canvas.setFont("Helvetica", 6.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(MARGIN, 7 * mm, f"Statut : {doc.status_label} · À afficher sur les lieux de travail · "
                                       f"Cases grisées réservées à l'approbateur")
    canvas.drawRightString(w - MARGIN, 7 * mm, f"{doc.permit_number} · Page {doc.page}")
    canvas.restoreState()


def build_permit_pdf(permit):
    buf = BytesIO()
    ctx = Ctx(permit)
    doc = BaseDocTemplate(buf, pagesize=A4, title=f"Permis {permit.number}", author=ctx.org_name or "ElectroPermit",
                          leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN, bottomMargin=12 * mm)
    doc.permit_number = permit.number
    doc.status_label = permit.get_status_display()
    pw, ph = A4
    lw, lh = landscape(A4)
    doc.addPageTemplates([
        PageTemplate("portrait", [Frame(MARGIN, 12 * mm, pw - 2 * MARGIN, ph - MARGIN - 12 * mm, id="p",
                                        leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)],
                     onPage=page_decor, pagesize=A4),
        PageTemplate("landscape", [Frame(MARGIN, 12 * mm, lw - 2 * MARGIN, lh - MARGIN - 12 * mm, id="l",
                                         leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)],
                     onPage=page_decor, pagesize=landscape(A4)),
    ])
    story = []
    build_permit(ctx, story)
    story += [NextPageTemplate("landscape"), PageBreak()]
    build_analysis(ctx, story)
    story += [NextPageTemplate("portrait"), PageBreak()]
    build_annexes(ctx, story)
    doc.build(story)
    return buf.getvalue()
