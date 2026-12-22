"""
High-level Orchestrator Service for e-Meterai single stamping.
Generates in-memory SPK PDF, calculates last-page coordinates, interacts with provider,
saves the stamped PDF to storage, and updates StampedContractDocument metadata.
"""

from __future__ import annotations

import io
import logging
import os
import threading
from typing import Any, Dict, Optional, Tuple

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.utils import timezone

from .base import BaseMeteraiProvider, StampingResult, UploadResult
from django_forms_workflows.company_profiles import (
    format_komponen_biaya_legal_text,
    calculate_spk_incentive_breakdown,
)

from reportlab.pdfgen import canvas
from reportlab.lib import colors

logger = logging.getLogger(__name__)


_SPK_FONT_REGISTERED = False
_SPK_FONT_REGULAR = "LiberationSans"
_SPK_FONT_BOLD = "LiberationSans-Bold"


def _ensure_spk_fonts():
    """Register Liberation Sans TTF (metric-compatible with Arial) once for ReportLab."""
    global _SPK_FONT_REGISTERED, _SPK_FONT_REGULAR, _SPK_FONT_BOLD
    if _SPK_FONT_REGISTERED:
        return _SPK_FONT_REGULAR, _SPK_FONT_BOLD
    try:
        import os
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        font_dir = "/usr/share/fonts/truetype/liberation"
        reg_path = os.path.join(font_dir, "LiberationSans-Regular.ttf")
        bold_path = os.path.join(font_dir, "LiberationSans-Bold.ttf")
        ital_path = os.path.join(font_dir, "LiberationSans-Italic.ttf")
        bi_path = os.path.join(font_dir, "LiberationSans-BoldItalic.ttf")

        if all(os.path.exists(p) for p in (reg_path, bold_path, ital_path, bi_path)):
            if "LiberationSans" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("LiberationSans", reg_path))
                pdfmetrics.registerFont(TTFont("LiberationSans-Bold", bold_path))
                pdfmetrics.registerFont(TTFont("LiberationSans-Italic", ital_path))
                pdfmetrics.registerFont(TTFont("LiberationSans-BoldItalic", bi_path))
                pdfmetrics.registerFontFamily(
                    "LiberationSans",
                    normal="LiberationSans",
                    bold="LiberationSans-Bold",
                    italic="LiberationSans-Italic",
                    boldItalic="LiberationSans-BoldItalic",
                )
            _SPK_FONT_REGULAR = "LiberationSans"
            _SPK_FONT_BOLD = "LiberationSans-Bold"
        else:
            _SPK_FONT_REGULAR = "Helvetica"
            _SPK_FONT_BOLD = "Helvetica-Bold"
    except Exception:
        _SPK_FONT_REGULAR = "Helvetica"
        _SPK_FONT_BOLD = "Helvetica-Bold"
    _SPK_FONT_REGISTERED = True
    return _SPK_FONT_REGULAR, _SPK_FONT_BOLD


class NumberedCanvas(canvas.Canvas):
    """
    Two-pass dynamic canvas:
    1. Collects page states on first pass.
    2. In save(), calculates total pages and renders dynamic footers ('- %d -')
       on every actual page at bottom center (x = 595.28 / 2.0, y = 16).
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_page_decorations(num_pages)
            super().showPage()
        super().save()

    def draw_page_decorations(self, page_count):
        self.saveState()
        # Footer: - %d - on bottom center
        font_reg, _ = _ensure_spk_fonts()
        self.setFont(font_reg, 9)
        self.setFillColor(colors.HexColor("#334155"))
        page_text = f"- {self._pageNumber} -"
        self.drawCentredString(595.28 / 2.0, 16, page_text)
        self.restoreState()


class EMeteraiService:
    """
    High-level orchestrator service for e-Meterai stamping workflow.
    """

    @staticmethod
    def format_user_error(raw_error: Optional[str], doc_no: str = "", context: str = "detail") -> str:
        """Map raw provider/technical error strings into clean Indonesian UI messages without raw JSON."""
        raw_text = str(raw_error or "").strip()
        if not raw_text:
            return ""
        err_low = raw_text.lower()
        doc_label = str(doc_no or "dokumen").strip() or "dokumen"

        if "insufficient quota" in err_low or "http 402" in err_low or "kuota" in err_low:
            if context == "flash":
                return (
                    f"Pengajuan {doc_label} berhasil disetujui, namun pembubuhan e-Meterai belum dapat "
                    "diproses karena kuota e-Meterai habis. Silakan hubungi tim terkait untuk pengisian "
                    "kuota, lalu coba proses ulang pada halaman detail."
                )
            return (
                "Pembubuhan e-Meterai belum dapat diproses karena kuota e-Meterai habis. "
                "Silakan hubungi tim terkait untuk pengisian kuota, lalu coba proses ulang."
            )

        if "ip whitelist" in err_low or "http 403" in err_low or "forbidden" in err_low:
            if context == "flash":
                return (
                    f"Pengajuan {doc_label} berhasil disetujui, namun pembubuhan e-Meterai terkendala "
                    "IP server yang belum terdaftar di whitelist EzMeterai. Silakan hubungi administrator, "
                    "lalu coba proses ulang pada halaman detail."
                )
            return "IP publik server belum terdaftar di whitelist EzMeterai (403). Silakan hubungi administrator."

        if "http 401" in err_low or "unauthorized" in err_low or "api key" in err_low:
            if context == "flash":
                return (
                    f"Pengajuan {doc_label} berhasil disetujui, namun autentikasi layanan e-Meterai gagal. "
                    "Silakan hubungi administrator, lalu coba proses ulang pada halaman detail."
                )
            return "Autentikasi layanan e-Meterai belum valid. Silakan hubungi administrator."

        if any(tok in err_low for tok in ("timeout", "timed out", "network error", "connection", "http 500", "http 502", "http 503", "http 504")):
            if context == "flash":
                return (
                    f"Pengajuan {doc_label} berhasil disetujui, namun koneksi ke layanan e-Meterai sedang "
                    "terganggu sementara. Silakan coba proses ulang pada halaman detail."
                )
            return "Koneksi ke layanan e-Meterai sedang terganggu sementara. Silakan coba proses ulang."

        if context == "flash":
            return (
                f"Pengajuan {doc_label} berhasil disetujui, namun pembubuhan e-Meterai belum dapat "
                "diselesaikan saat ini. Silakan hubungi tim terkait atau coba proses ulang pada halaman detail."
            )
        return "Pembubuhan e-Meterai belum dapat diselesaikan saat ini. Silakan hubungi tim terkait atau coba proses ulang."

    @classmethod
    def get_provider(cls, provider_name: Optional[str] = None) -> BaseMeteraiProvider:
        from . import get_meterai_provider
        return get_meterai_provider(provider_name)

    @classmethod
    def get_stamping_coordinates(cls, pdf_bytes: Optional[bytes] = None) -> Tuple[float, float, float, float]:
        """
        Return (llx, lly, urx, ury) in standard PDF points.
        Default A4 placement centered symmetrically between PIHAK PERTAMA and PIHAK KEDUA:
        A4 width: 595.28 pt -> Center: 297.64 pt.
        e-Meterai dimensions: 54.0pt width x 52.0pt height.
        llx = 297.64 - 27.0 = 270.64
        urx = 297.64 + 27.0 = 324.64
        Default signature row height: lly = 119.0, ury = 171.0.

        If pdf_bytes is provided, dynamically resolves the exact Y coordinate
        of the e-meterai table slot from the PDF stream to ensure pixel-perfect
        alignment regardless of page content height / grid table variations.
        """
        default_llx = 270.64
        default_urx = 324.64
        default_lly = 119.0
        default_ury = 171.0

        llx = float(getattr(settings, "EMATERAI_POS_LLX", default_llx))
        lly = float(getattr(settings, "EMATERAI_POS_LLY", default_lly))
        urx = float(getattr(settings, "EMATERAI_POS_URX", default_urx))
        ury = float(getattr(settings, "EMATERAI_POS_URY", default_ury))

        # Safeguard: if settings still contain legacy left-aligned coordinates (e.g. 45.0 / 145.0),
        # force center column coordinates to avoid stamping over PIHAK PERTAMA (Direktur).
        if llx < 150.0:
            llx = default_llx
            urx = default_urx

        if pdf_bytes:
            try:
                import io
                import re
                from pypdf import PdfReader
                r = PdfReader(io.BytesIO(pdf_bytes))
                p_last = r.pages[-1]
                content = p_last.get_contents().get_data().decode('latin-1')
                idx_pihak = content.find('PIHAK PERTAMA')
                if idx_pihak != -1:
                    prefix = content[:idx_pihak]
                    # Find transformation matrix of signature table right before PIHAK PERTAMA
                    m = re.findall(r'1 0 0 1 [\d\.]+ ([\d\.]+) cm', prefix)
                    if m:
                        y_table = float(m[-1])
                        dynamic_lly = round(y_table + 25.0, 1)
                        dynamic_ury = round(dynamic_lly + 52.0, 1)
                        return (llx, dynamic_lly, urx, dynamic_ury)
            except Exception as e:
                logger.warning("Could not dynamically resolve stamping coordinates: %s", e)

        return (llx, lly, urx, ury)

    @classmethod
    def generate_spk_pdf_bytes(
        cls,
        submission,
        for_stamping: bool = False,
        show_emeterai_placeholder: Optional[bool] = None,
    ) -> Tuple[bytes, int]:
        """
        Generate in-memory PDF bytes of the SPK contract and return (pdf_bytes, page_count).
        For permohonan-kontrak, directly uses high-fidelity ReportLab generator to guarantee
        exact NumberedCanvas pagination (- %d -) and pixel-perfect e-meterai placement.
        The blue e-Meterai placeholder box is ONLY rendered when ``show_emeterai_placeholder=True``
        (and never when ``for_stamping=True``); download/final PDFs default to clean blank space.
        For other forms, uses DocumentTemplate + WeasyPrint with ReportLab fallback.
        """
        effective_show_placeholder = bool(show_emeterai_placeholder) and not for_stamping
        form_def = getattr(submission, "form_definition", None)
        if form_def and getattr(form_def, "slug", "") == "permohonan-kontrak":
            # Permohonan Kontrak: Prioritaskan ReportLab engine murni
            pdf_bytes = cls._generate_reportlab_spk_pdf(
                submission,
                for_stamping=for_stamping,
                show_emeterai_placeholder=effective_show_placeholder,
            )
            page_count = cls._get_pdf_page_count(pdf_bytes)
            return pdf_bytes, page_count

        from django_forms_workflows.models import DocumentTemplate
        custom_template = DocumentTemplate.objects.filter(
            form_definition=form_def, is_default=True, is_active=True
        ).first()

        html_content = ""
        if custom_template:
            html_content = custom_template.render(submission)
        else:
            html_content = f"<h1>Surat Perjanjian Kerjasama #{getattr(submission, 'id', 0)}</h1><p>Form: {form_def.name if form_def else 'General'}</p>"

        # 1. Try WeasyPrint for generic forms
        try:
            from weasyprint import HTML
            pdf_bytes = HTML(string=html_content).write_pdf()
            page_count = cls._get_pdf_page_count(pdf_bytes)
            return pdf_bytes, page_count
        except Exception as wp_exc:
            logger.warning(
                "WeasyPrint unavailable (%s). Falling back to ReportLab engine for submission #%s",
                wp_exc,
                getattr(submission, "id", 0),
            )

        # 2. Fallback to ReportLab pure python generator
        pdf_bytes = cls._generate_reportlab_spk_pdf(
            submission,
            for_stamping=for_stamping,
            show_emeterai_placeholder=effective_show_placeholder,
        )
        page_count = cls._get_pdf_page_count(pdf_bytes)
        return pdf_bytes, page_count

    @classmethod
    def _get_pdf_page_count(cls, pdf_bytes: bytes) -> int:
        """Parse total page count from PDF bytes using pypdf."""
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(pdf_bytes))
            return len(reader.pages) or 1
        except Exception as exc:
            logger.warning("Could not parse page count via pypdf (%s), defaulting to 1", exc)
            return 1

    @classmethod
    def _generate_reportlab_spk_pdf(
        cls,
        submission,
        for_stamping: bool = False,
        show_emeterai_placeholder: bool = False,
    ) -> bytes:
        """
        High-fidelity corporate ReportLab generator for SPK document.
        Produces an official multi-page A4 PDF matching DocumentTemplate ID 1:
        - Kop Surat resmi dan Nomor SPK cabang
        - Data Para Pihak (Pihak Pertama & Kedua lengkap)
        - Bab I (Penunjukan & Periode), Bab II (Target & Insentif), Bab III (Display & Promo)
        - Bab IV (Tabel Tier Support), Bab V (TOP, Diskon DO, Pajak PPh)
        - Render tabel dinamis dari payload submission (target_incentive, discount_scheme, tier_support)
        - Blok tanda tangan proporsional 3 kolom dengan slot e-meterai presisi [45, 75, 145, 175]
        """
        import base64
        import json
        import re
        import os
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.platypus import (
            SimpleDocTemplate,
            Paragraph,
            Spacer,
            Table,
            TableStyle,
            KeepTogether,
            Image as RLImage,
            HRFlowable,
            PageBreak,
            CondPageBreak,
        )
        from reportlab.lib import colors
        from django.utils import timezone
        from django_forms_workflows.company_profiles import (
            DEFAULT_COURT_JURISDICTION,
            resolve_company_profile,
            get_company_logo_abs_path,
            format_official_spk_number,
            format_date_indonesia,
            normalize_contract_duration,
            build_spk_incentive_matrix_data,
            get_brand_default_discount_rows,
        )

        form_data = submission.form_data or {}
        comp_prof = resolve_company_profile(form_data=form_data, submission=submission, user=submission.submitter)
        perusahaan = comp_prof["display_name"]

        buffer = io.BytesIO()
        spk_title = form_data.get("nomor_spk") or f"SPK_Submission_{getattr(submission, 'id', 0)}"
        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            leftMargin=45,
            rightMargin=45,
            topMargin=60,
            bottomMargin=28,
            title=str(spk_title),
            author=perusahaan or "PT Royal Abadi Sejahtera",
        )

        styles = getSampleStyleSheet()
        font_reg, font_bold = _ensure_spk_fonts()

        title_style = ParagraphStyle(
            "SPKTitle",
            parent=styles["Heading1"],
            fontName=font_bold,
            fontSize=13,
            leading=16,
            alignment=1,  # Center
            textColor=colors.HexColor("#111827"),
            spaceAfter=2,
            keepWithNext=True,
        )
        subtitle_style = ParagraphStyle(
            "SPKSubtitle",
            parent=styles["Normal"],
            fontName=font_bold,
            fontSize=11,
            leading=14,
            alignment=1,  # Center
            textColor=colors.HexColor("#111827"),
            spaceAfter=8,
            keepWithNext=True,
        )
        bab_heading_style = ParagraphStyle(
            "SPKBabHeading",
            parent=styles["Normal"],
            fontName=font_bold,
            fontSize=11,
            leading=14,
            alignment=1,  # Center
            textColor=colors.HexColor("#111827"),
            spaceBefore=7,
            spaceAfter=2,
            keepWithNext=True,
        )
        pasal_heading_style = ParagraphStyle(
            "SPKPasalHeading",
            parent=styles["Normal"],
            fontName=font_bold,
            fontSize=11,
            leading=14,
            alignment=1,  # Center
            textColor=colors.HexColor("#111827"),
            spaceBefore=4,
            spaceAfter=2,
            keepWithNext=True,
        )
        body_style = ParagraphStyle(
            "SPKBody",
            parent=styles["Normal"],
            fontName=font_reg,
            fontSize=11,
            leading=14.5,
            alignment=4,  # Justified
            textColor=colors.HexColor("#111827"),
            spaceAfter=3,
        )
        body_center_style = ParagraphStyle(
            "SPKBodyCenter",
            parent=styles["Normal"],
            fontName=font_reg,
            fontSize=11,
            leading=14.5,
            alignment=1,  # Center
            textColor=colors.HexColor("#111827"),
            spaceAfter=3,
        )
        th_style = ParagraphStyle(
            "SPKTableHeader",
            parent=styles["Normal"],
            fontName=font_bold,
            fontSize=11,
            leading=13.5,
            alignment=1,  # Center
            textColor=colors.HexColor("#111827"),
        )
        cell_style = ParagraphStyle(
            "SPKCell",
            parent=styles["Normal"],
            fontName=font_reg,
            fontSize=11,
            leading=13.5,
            textColor=colors.HexColor("#111827"),
        )
        cell_bold_style = ParagraphStyle(
            "SPKCellBold",
            parent=styles["Normal"],
            fontName=font_bold,
            fontSize=11,
            leading=13.5,
            textColor=colors.HexColor("#111827"),
        )
        cell_center_style = ParagraphStyle(
            "SPKCellCenter",
            parent=styles["Normal"],
            fontName=font_reg,
            fontSize=11,
            leading=13.5,
            alignment=1,  # Center
            textColor=colors.HexColor("#111827"),
        )
        inc_cell_left = ParagraphStyle(
            "SPKIncCellLeft",
            parent=styles["Normal"],
            fontName=font_reg,
            fontSize=11,
            leading=13.5,
            alignment=0,  # Left
            textColor=colors.HexColor("#111827"),
        )
        inc_cell_center = ParagraphStyle(
            "SPKIncCellCenter",
            parent=styles["Normal"],
            fontName=font_reg,
            fontSize=11,
            leading=13.5,
            alignment=1,  # Center
            textColor=colors.HexColor("#111827"),
        )

        def build_incentive_table(calc_data):
            t_data = [
                [
                    Paragraph("Insentive Reward", inc_cell_left),
                    Paragraph("=", inc_cell_center),
                    Paragraph(f"Rp. {calc_data.get('reward_nominal', '-')}", inc_cell_left),
                    Paragraph(f"( {calc_data.get('reward_rate', '-')} x Pencapaian Omzet )", inc_cell_left),
                ],
                [
                    Paragraph("Pph 23 Untuk Insentive Kontrak", inc_cell_left),
                    Paragraph("=", inc_cell_center),
                    Paragraph(f"Rp. {calc_data.get('pph_nominal', '-')}", inc_cell_left),
                    Paragraph(f"( Insentive x {calc_data.get('pph_rate', '15%')} )", inc_cell_left),
                ],
                [
                    Paragraph("Netto Reward", inc_cell_left),
                    Paragraph("=", inc_cell_center),
                    Paragraph(f"Rp. {calc_data.get('netto_nominal', '-')}", inc_cell_left),
                    Paragraph("(Total Insentive – Pph 23)", inc_cell_left),
                ],
            ]
            t_style = TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 1.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ])
            return Table(t_data, colWidths=[175, 15, 115, 200], style=t_style, hAlign="CENTER")
        cell_right_style = ParagraphStyle(
            "SPKCellRight",
            parent=styles["Normal"],
            fontName=font_reg,
            fontSize=11,
            leading=13.5,
            alignment=2,  # Right
            textColor=colors.HexColor("#111827"),
        )
        cell_right_bold_style = ParagraphStyle(
            "SPKCellRightBold",
            parent=styles["Normal"],
            fontName=font_bold,
            fontSize=11,
            leading=13.5,
            alignment=2,  # Right
            textColor=colors.HexColor("#111827"),
        )
        matrix_th_style = ParagraphStyle(
            "SPKMatrixTH",
            parent=styles["Normal"],
            fontName=font_bold,
            fontSize=11,
            leading=13.5,
            alignment=1,  # Center
            textColor=colors.HexColor("#111827"),
        )
        matrix_cell_left = ParagraphStyle(
            "SPKMatrixCellLeft",
            parent=styles["Normal"],
            fontName=font_reg,
            fontSize=11,
            leading=13.5,
            alignment=0,  # Left
            textColor=colors.HexColor("#111827"),
        )
        matrix_cell_center = ParagraphStyle(
            "SPKMatrixCellCenter",
            parent=styles["Normal"],
            fontName=font_reg,
            fontSize=11,
            leading=13.5,
            alignment=1,  # Center
            textColor=colors.HexColor("#111827"),
        )

        def build_incentive_matrix_table(f_data):
            m_rows = build_spk_incentive_matrix_data(f_data)
            t_data = [
                [
                    Paragraph("Target Tahunan", matrix_th_style),
                    Paragraph("Insentif", matrix_th_style),
                    "",
                    Paragraph("PPH", matrix_th_style),
                    "",
                    Paragraph("Nilai Netto (Rp)", matrix_th_style),
                ],
                [
                    "",
                    Paragraph("%", matrix_th_style),
                    Paragraph("Value", matrix_th_style),
                    Paragraph("%", matrix_th_style),
                    Paragraph("Value", matrix_th_style),
                    "",
                ]
            ]
            for r in m_rows:
                t_data.append([
                    Paragraph(r["target_tahunan_fmt"], matrix_cell_left),
                    Paragraph(r["incentive_pct_str"], matrix_cell_center),
                    Paragraph(r["incentive_val_fmt"], cell_right_style),
                    Paragraph(r["pph_pct_str"], matrix_cell_center),
                    Paragraph(r["pph_val_fmt"], cell_right_style),
                    Paragraph(r["netto_val_fmt"], cell_right_bold_style),
                ])
            t_matrix_style = TableStyle([
                ("SPAN", (0, 0), (0, 1)),
                ("SPAN", (1, 0), (2, 0)),
                ("SPAN", (3, 0), (4, 0)),
                ("SPAN", (5, 0), (5, 1)),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("BACKGROUND", (0, 0), (-1, 1), colors.HexColor("#f1f5f9")),
                ("ALIGN", (0, 0), (-1, 1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ])
            return Table(t_data, colWidths=[105, 42, 95, 42, 95, 126], repeatRows=2, style=t_matrix_style, hAlign="CENTER")

        def format_rupiah(val):
            if val is None or val == "":
                return "-"
            try:
                cleaned = re.sub(r"[^\d.-]", "", str(val))
                if cleaned:
                    num = float(cleaned)
                    return f"Rp {int(round(num)):,}".replace(",", ".")
            except Exception:
                pass
            return str(val)

        def parse_grid_data(raw):
            if not raw:
                return []
            if isinstance(raw, list):
                return [r for r in raw if isinstance(r, dict)]
            if isinstance(raw, str) and raw.strip().startswith("[") and raw.strip().endswith("]"):
                try:
                    parsed = json.loads(raw.strip())
                    if isinstance(parsed, list):
                        return [r for r in parsed if isinstance(r, dict)]
                except Exception:
                    pass
            return []

        pihak_1_nama = comp_prof["director_name"]
        pihak_1_jabatan = f"{comp_prof['director_title']} {perusahaan}"
        pihak_1_alamat = comp_prof["factory_address"]
        rekening_bank = str(form_data.get("bank_perusahaan") or "").strip() or comp_prof["bank_name"]
        rekening_no = str(form_data.get("nomor_rekening_perusahaan") or "").strip() or comp_prof["bank_account_no"]
        rekening_an = str(form_data.get("atas_nama_rekening") or "").strip() or comp_prof["bank_account_name"]
        rekening_display = str(form_data.get("rekening_perusahaan") or "").strip() or f"{rekening_bank} {rekening_no} a/n {rekening_an}"
        domisili_pn = comp_prof.get("court_jurisdiction") or DEFAULT_COURT_JURISDICTION
        logo_path = get_company_logo_abs_path(company_name=perusahaan, submission=submission, user=submission.submitter)

        nama_toko = (form_data.get("nama_toko") or "Mitra Toko").strip().upper()
        nama_pemilik = (form_data.get("nama_pemilik") or "Pemilik Toko").strip().upper()
        alamat_toko = form_data.get("alamat_toko") or "—"
        kota_toko = form_data.get("kota") or form_data.get("cabang") or "Bandung"
        
        no_npwp = str(form_data.get("nomor_npwp") or "").strip()
        no_nik = str(form_data.get("nomor_nik") or form_data.get("nomor_identitas") or "").strip()
        nik_val = no_nik if no_nik and no_nik not in ("—", "-") else "—"
        npwp_val = no_npwp if no_npwp and no_npwp not in ("—", "-") else "—"
        if no_nik and no_npwp and no_nik not in ("—", "-") and no_npwp not in ("—", "-"):
            nik_npwp_val = f"{no_nik} / {no_npwp}"
        elif no_nik and no_nik not in ("—", "-"):
            nik_npwp_val = no_nik
        elif no_npwp and no_npwp not in ("—", "-"):
            nik_npwp_val = no_npwp
        else:
            nik_npwp_val = "—"

        no_email = form_data.get("email") or "—"
        jenis_pajak = form_data.get("jenis_pajak") or "Exclude PPN"

        brand = (form_data.get("brand") or "LADY").strip().upper()
        if "LADY" in brand:
            brand = "LADY AMERICANA"
        elif "ELITE" in brand:
            brand = "ELITE"
        elif "SERENITY" in brand:
            brand = "SERENITY"
        elif "ROYAL" in brand or "FOAM" in brand:
            brand = "ROYAL FOAM"
        elif "CLASSIC" in brand:
            brand = "CLASSIC"
        cabang = form_data.get("cabang") or "TANGERANG"
        tgl_mulai = format_date_indonesia(form_data.get("tanggal_mulai") or "01/10/2026")
        tgl_akhir = format_date_indonesia(form_data.get("tanggal_berakhir") or "30/09/2027")
        durasi = normalize_contract_duration(
            form_data.get("durasi") or "12 Bulan",
            start_val=form_data.get("tanggal_mulai"),
            end_val=form_data.get("tanggal_berakhir"),
        )
        grace_period = form_data.get("grace_period") or "1 Bulan"

        spk_raw = form_data.get("nomor_spk") or ""
        if not spk_raw or "OTOMATIS" in spk_raw.upper() or spk_raw.startswith("SPK-") or "{" in spk_raw or "/" not in spk_raw:
            no_spk = format_official_spk_number(submission.id, brand, cabang, submission.submitted_at or timezone.now(), company_profile=comp_prof, perusahaan=form_data.get("perusahaan"))
        else:
            no_spk = spk_raw

        raw_target = form_data.get("nilai_target")
        target_rp = format_rupiah(raw_target) if raw_target else "-"

        pct_promo_raw = form_data.get("persen_support") or form_data.get("pct_support_promo") or "5"
        try:
            pct_promo = str(pct_promo_raw).replace("%", "").strip()
        except Exception:
            pct_promo = "5"
        top = form_data.get("top") or "30"
        jenis_pencairan_insentif = form_data.get("jenis_pencairan_insentif") or "Transfer/Giro"

        tgl_ttd = format_date_indonesia(form_data.get("tanggal_penandatanganan") or timezone.now().date())
        # Standardisasi kota penandatanganan SPK resmi selalu 'Bandung'
        kota_ttd = "Bandung"

        # Check Support Promosi vs Standard
        raw_supp = form_data.get("is_sales_support") or form_data.get("tipe_kontrak")
        is_sales_support = raw_supp in (
            True, "True", "true", "1", 1, "on",
            "Sales Support (Support Promosi)", "Sales Support", "sales_support"
        ) or form_data.get("is_support_provided") in (True, "True", "true", "1", 1, "on")
        has_support = is_sales_support
        p_offset = 1 if is_sales_support else 0

        elements = []

        # Precompute centered header logo image & dimensions once (drawn on every page via onPage)
        logo_bytes = None
        fit_w, fit_h = 0.0, 0.0
        if logo_path and os.path.exists(logo_path):
            try:
                from PIL import Image as PILImage
                with PILImage.open(logo_path) as pil_im:
                    img_w, img_h = pil_im.size
                max_w, max_h = 92.0, 34.0
                aspect = img_w / float(img_h) if img_h else 1.0
                if aspect > (max_w / max_h):
                    fit_w = max_w
                    fit_h = max_w / aspect
                else:
                    fit_h = max_h
                    fit_w = max_h * aspect
                with open(logo_path, "rb") as lf:
                    logo_bytes = lf.read()
            except Exception as e:
                logger.warning("Failed to preload header logo image: %s", e)

        def draw_page_header_logo(canv, _doc):
            if not logo_bytes or fit_w <= 0 or fit_h <= 0:
                return
            try:
                from reportlab.lib.utils import ImageReader
                canv.saveState()
                page_w, page_h = A4
                x = (page_w - fit_w) / 2.0
                y = page_h - 16.0 - fit_h
                canv.drawImage(
                    ImageReader(io.BytesIO(logo_bytes)),
                    x,
                    y,
                    width=fit_w,
                    height=fit_h,
                    mask="auto",
                    preserveAspectRatio=True,
                )
                canv.restoreState()
            except Exception as e:
                logger.warning("Failed to draw page header logo: %s", e)

        # ==================== HALAMAN 1 ====================
        elements.append(Paragraph("SURAT PERJANJIAN KERJASAMA", title_style))
        elements.append(Paragraph(f"<b>{no_spk}</b>", subtitle_style))

        # Preamble
        elements.append(Paragraph("Yang bertanda tangan di bawah ini :", body_style))

        # Identitas Para Pihak Table - Fixed widths & aligned colons (:) with 28pt indent
        party_table_col_widths = [28, 82, 12, 383]
        parties_data = [
            ["", Paragraph("Nama", cell_style), Paragraph(":", cell_center_style), Paragraph(f"<b>{pihak_1_nama}</b>", cell_bold_style)],
            ["", Paragraph("Jabatan", cell_style), Paragraph(":", cell_center_style), Paragraph(f"<b>{pihak_1_jabatan}</b>", cell_bold_style)],
            ["", Paragraph("Alamat", cell_style), Paragraph(":", cell_center_style), Paragraph(pihak_1_alamat, cell_style)],
            [Paragraph(f"Selanjutnya disebut sebagai <b>PIHAK PERTAMA</b> selaku Produsen produk Springbed merk <b>“{brand}”</b>", body_style), "", "", ""],
            ["", Paragraph("Nama", cell_style), Paragraph(":", cell_center_style), Paragraph(f"<b>{nama_pemilik}</b>", cell_bold_style)],
            ["", Paragraph("Pemilik Tk.", cell_style), Paragraph(":", cell_center_style), Paragraph(f"<b>{nama_toko}</b>", cell_bold_style)],
            ["", Paragraph("Alamat", cell_style), Paragraph(":", cell_center_style), Paragraph(f"{alamat_toko}, {kota_toko}" if kota_toko not in alamat_toko else alamat_toko, cell_style)],
            ["", Paragraph("NIK", cell_style), Paragraph(":", cell_center_style), Paragraph(nik_val, cell_style)],
            ["", Paragraph("NPWP", cell_style), Paragraph(":", cell_center_style), Paragraph(npwp_val, cell_style)],
            ["", Paragraph("Email", cell_style), Paragraph(":", cell_center_style), Paragraph(no_email, cell_style)],
            [Paragraph(f"Selanjutnya disebut sebagai <b>PIHAK KEDUA</b> Dealer produk Springbed merk <b>“{brand}”</b>", body_style), "", "", ""],
        ]
        t_parties = Table(parties_data, colWidths=party_table_col_widths)
        t_parties.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0, colors.transparent),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("SPAN", (0, 3), (3, 3)),
                    ("SPAN", (0, 10), (3, 10)),
                    ("TOPPADDING", (0, 0), (-1, -1), 1.5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
                    ("BOTTOMPADDING", (0, 3), (-1, 3), 4),
                    ("BOTTOMPADDING", (0, 10), (-1, 10), 4),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ]
            )
        )
        elements.append(t_parties)

        elements.append(
            Paragraph(
                f"Dalam upaya meningkatkan kerjasama dalam penjualan produk <b>{brand}</b>, kedua belah pihak di atas sepakat untuk "
                f"menandatangani kontrak perjanjian kerja sama dengan mengikuti syarat – syarat dan ketentuan – ketentuan sebagai berikut :",
                body_style,
            )
        )

        # BAB I
        elements.append(Paragraph("<b>BAB I<br/>OBJEK PERJANJIAN</b>", bab_heading_style))
        elements.append(Paragraph("<u><b>Pasal 1</b></u>", pasal_heading_style))
        elements.append(
            Paragraph(
                f"<b>Pihak Pertama</b> menitipkan/menjual kepada <b>Pihak Kedua</b> Produk Springbed dengan merk “ <b>{brand}</b> “ untuk dijual oleh <b>Pihak Kedua</b> "
                f"pada tempat yang telah diberitahukan dan disetujui oleh <b>Pihak Pertama</b> dengan mengacu pada ketentuan Volume dan Harga Penjualan yang telah di sepakati.",
                body_style,
            )
        )
        elements.append(Paragraph("<u><b>Pasal 2</b></u>", pasal_heading_style))
        elements.append(
            Paragraph(
                f"Omzet penjualan <b>{brand}</b> <b>PIHAK KEDUA</b> dihitung berdasarkan harga setelah dikurangi potongan retur, discount dan potongan – potongan lainnya (harga netto), "
                f"berdasarkan price list yang berlaku mulai tanggal 1 Februari 2023 dan mengikuti perubahannya. (Harga tidak mengikat)",
                body_style,
            )
        )

        # BAB II (Pasal 3 & Tabel Target)
        elements.append(Paragraph("<b>BAB II<br/>VOLUME PENJUALAN dan PENGHARGAAN – PERIODE KONTRAK - SKEMA DISCOUNT</b>", bab_heading_style))
        elements.append(Paragraph("<u><b>Pasal 3</b></u>", pasal_heading_style))

        grid_target = parse_grid_data(form_data.get("target_incentive_scheme") or form_data.get("target_incentive"))
        raw_target = form_data.get("nilai_target")
        target_rp = format_rupiah(raw_target) if raw_target else "-"

        # Fallback bertingkat: Jika target_rp kosong/strip, ambil dari baris pertama grid_target
        if target_rp in ("-", "", "Rp 0") and grid_target:
            first_val = grid_target[0].get("target_bulanan")
            if first_val:
                target_rp = format_rupiah(first_val)

        p3_ayat1 = Paragraph(
            "(1) Para Pihak sepakat bahwa Target Volume Penjualan produk selama jangka waktu perjanjian, dijelaskan seperti tabel dibawah ini.",
            body_style,
        )
        p3_ayat2 = Paragraph(
            "(2) Pihak Kedua wajib memenuhi Volume Penjualan yang telah ditentukan dalam perjanjian ini.",
            body_style,
        )

        target_table_data = [
            [
                Paragraph("Target Bulanan", th_style),
                Paragraph("Ketentuan Pajak", th_style),
                Paragraph("Insentif (%)", th_style),
                Paragraph("Keterangan", th_style),
            ]
        ]
        if grid_target:
            for r in grid_target:
                t_bln = format_rupiah(r.get("target_bulanan"))
                pajak_str = "Exclude PPN"
                inc_val = f"{r.get('incentive_pct', 0)}%"
                ket = r.get("keterangan") or "-"
                target_table_data.append([
                    Paragraph(t_bln, cell_center_style),
                    Paragraph(pajak_str, cell_center_style),
                    Paragraph(inc_val, cell_center_style),
                    Paragraph(ket, cell_center_style),
                ])
        else:
            target_table_data.append([
                Paragraph(target_rp if target_rp != "-" else "Target Bulanan Sesuai Kesepakatan", cell_center_style),
                Paragraph("Exclude PPN", cell_center_style),
                Paragraph("Sesuai Skema", cell_center_style),
                Paragraph("Diverifikasi setiap akhir bulan kalender", cell_center_style),
            ])
        t_target = Table(target_table_data, colWidths=[125, 90, 75, 215], repeatRows=1, hAlign="CENTER")
        t_target.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f8fafc")),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#94a3b8")),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )

        elements.append(p3_ayat1)
        elements.append(Spacer(1, 2))
        elements.append(t_target)
        elements.append(Spacer(1, 2))
        elements.append(p3_ayat2)

        # Discount Scheme Table Shared Builder
        grid_disc = parse_grid_data(form_data.get("discount_scheme"))
        disc_table_data = [
            [
                Paragraph("Komponen", th_style),
                Paragraph("Nilai", th_style),
                Paragraph("Tipe", th_style),
                Paragraph("Keterangan", th_style),
            ]
        ]
        disc_order = {
            'md1': 1, 'md2': 2, 'mtop': 3, 'md3': 3, 'md4': 4,
            'mthmt': 5, 'thematic': 5, 'mtht': 5, 'mprto': 6, 'mlcd': 7
        }
        if not grid_disc:
            grid_disc = get_brand_default_discount_rows(brand)

        if grid_disc:
            sorted_disc = sorted(
                grid_disc,
                key=lambda x: disc_order.get(str(x.get("komponen") or "").strip().lower(), 99)
            )
            for r in sorted_disc:
                komp = str(r.get("komponen") or "Diskon Khusus").strip()
                komp_upper = komp.upper()
                if komp_upper == "MD3":
                    komp = "MTOP"
                    komp_upper = "MTOP"
                elif komp_upper in ("THEMATIC", "MTHT"):
                    komp = "MTHMT"
                    komp_upper = "MTHMT"

                is_mthmt = (komp_upper == "MTHMT")
                val_raw = r.get("nilai")
                if val_raw is not None and str(val_raw).strip() not in ("", "—", "-"):
                    val = str(val_raw).strip()
                    if not val.endswith("%") and str(r.get("tipe", "")).lower() == "persentase":
                        val += "%"
                else:
                    val = "—"
                tip = str(r.get("tipe") or "Persentase") if val != "—" else "—"
                default_ket = "Program Thematic Yang Berlaku" if is_mthmt else ("TOP" if komp_upper == "MTOP" else "—")
                ket = r.get("keterangan") or default_ket
                if komp_upper == "MTOP" and val == "—":
                    ket = "—"

                disc_table_data.append([
                    Paragraph(komp, cell_style),
                    Paragraph(val, cell_center_style),
                    Paragraph(tip, cell_center_style),
                    Paragraph(ket, cell_center_style),
                ])
        t_disc = Table(disc_table_data, colWidths=[125, 75, 90, 215], repeatRows=1, hAlign="CENTER")
        t_disc.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f8fafc")),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#94a3b8")),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )

        def build_rek_block(perusahaan_name, rek_an, rek_bank, rek_no):
            rek_intro = Paragraph(
                f"Pembayaran dianggap sah apabila dana telah masuk ke rekening <b>{perusahaan_name}</b>, dengan nomer rekening sbb :",
                body_style,
            )
            rek_table_data = [
                [Paragraph("<b>AN</b>", cell_bold_style), Paragraph("<b>:</b>", cell_center_style), Paragraph(f"<b>{rek_an}</b>", cell_bold_style)],
                [Paragraph("<b>BANK</b>", cell_bold_style), Paragraph("<b>:</b>", cell_center_style), Paragraph(f"<b>{rek_bank}</b>", cell_bold_style)],
                [Paragraph("<b>NO REK</b>", cell_bold_style), Paragraph("<b>:</b>", cell_center_style), Paragraph(f"<b>{rek_no}</b>", cell_bold_style)],
            ]
            t_rek = Table(rek_table_data, colWidths=[85, 12, 260], hAlign='CENTER')
            t_rek.setStyle(
                TableStyle(
                    [
                        ("GRID", (0, 0), (-1, -1), 0, colors.transparent),
                        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                        ("TOPPADDING", (0, 0), (-1, -1), 1),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                        ("LEFTPADDING", (0, 0), (-1, -1), 2),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                    ]
                )
            )
            rek_outro = Paragraph(
                "Walaupun nota asli sudah di serahkan / dititipkan oleh salesman maka belum dianggap sebagai pembayaran.",
                body_style,
            )
            return [rek_intro, Spacer(1, 4), t_rek, Spacer(1, 4), rek_outro]

        # ==================== KLAUSUL PASAL DOKUMEN SPK ====================
        # Mode Standar: 12 Pasal (p_offset = 0)
        # Mode Sales Support: 13 Pasal (p_offset = 1, Pasal 4 Support Promosi disisipkan)
        
        # HALAMAN 1
        if is_sales_support:
            komp_biaya_raw = form_data.get("komponen_biaya_support") or form_data.get("komponen_biaya")
            komp_biaya_text = format_komponen_biaya_legal_text(komp_biaya_raw)
            elements.append(Paragraph("<u><b>Pasal 4</b></u>", pasal_heading_style))
            p4_table = Table([
                [Paragraph("(1)", body_style), Paragraph(f"Pihak Pertama memberikan support promosi yang meliputi biaya ({komp_biaya_text}) kepada Pihak Kedua sebesar <b>{pct_promo}%</b>. Support promosi tersebut <b>TIDAK</b> meliputi biaya Billboard, Pajak Billboard, dan Backdrop apabila Pihak Kedua membuka cabang baru atau toko baru.", body_style)],
                [Paragraph("(2)", body_style), Paragraph("Support promosi ini dapat dicairkan setelah pembayaran <b>LUNAS</b>.", body_style)],
                [Paragraph("(3)", body_style), Paragraph("Grace period selama 1 (satu) bulan dari masa kontrak berakhir, apabila Pihak Kedua belum mencapai target.", body_style)],
            ], colWidths=[18, 487], hAlign='LEFT')
            p4_table.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]))
            elements.append(p4_table)

        elements.append(Paragraph(f"<u><b>Pasal {4 + p_offset}</b></u>", pasal_heading_style))
        elements.append(
            Paragraph(f"Perjanjian berlaku untuk Jangka Waktu <b>{durasi}</b> terhitung dari sejak tanggal <b>{tgl_mulai}</b> dan akan berakhir pada tanggal <b>{tgl_akhir}</b>.", body_style)
        )

        elements.append(Paragraph(f"<u><b>Pasal {5 + p_offset}</b></u>", pasal_heading_style))
        elements.append(Paragraph("Skema discount untuk penjualan Produk yang berlaku untuk Pihak Kedua dalam Perjanjian ini adalah sebagai berikut :", body_style))
        elements.append(t_disc)

        # ==================== PASAL INSENTIF (adaptif, tanpa logo di tengah isi) ====================
        pasal_insentif_heading = Paragraph(f"<u><b>Pasal {6 + p_offset}</b></u>", pasal_heading_style)
        p_insentif_intro = Paragraph(
            "(1) <b>Pihak Pertama</b> memberikan Insentif kepada <b>Pihak Kedua</b> saat perjanjian ini berakhir, "
            "atau ketika target penjualan sudah terpenuhi (mana yang lebih dulu tercapai) dan seluruh kewajiban "
            "pembayaran <b>Pihak Kedua</b> kepada <b>Pihak Pertama</b> telah selesai atau <b>LUNAS</b>. "
            "Adapun perhitungan insentif adalah sebagai berikut :",
            body_style,
        )
        t_matrix = build_incentive_matrix_table(form_data)
        p_insentif_outro = Paragraph(
            "<b>Insentif yang akan diberikan seperti perhitungan pada tabel di atas.</b><br/>"
            f"(2) Pencairan Insentif yang menjadi hak <b>Pihak Kedua</b> dapat diberikan melalui <b>{jenis_pencairan_insentif}</b>.",
            body_style,
        )
        elements.append(
            KeepTogether([
                pasal_insentif_heading,
                p_insentif_intro,
                Spacer(1, 4),
                t_matrix,
                Spacer(1, 4),
                p_insentif_outro,
            ])
        )

        # BAB III TATA CARA PEMBAYARAN
        elements.append(Paragraph("<b>BAB III<br/>TATA CARA PEMBAYARAN</b>", bab_heading_style))
        elements.append(Paragraph(f"<u><b>Pasal {7 + p_offset}</b></u>", pasal_heading_style))
        elements.append(
            Paragraph(
                f"Wajib melaksanakan Pembayaran kepada <b>Pihak Pertama</b> paling lambat <b>{top} hari</b> setelah tanggal pengiriman (selanjutnya disebut “Jangka Waktu Pembayaran”).",
                body_style,
            )
        )

        elements.append(Paragraph(f"<u><b>Pasal {8 + p_offset}</b></u>", pasal_heading_style))
        t_pasal8 = Table([
            [Paragraph("a.", body_style), Paragraph("Pihak Pertama dalam hal ini dapat menghilangkan diskon TOP jika Pihak Kedua tidak membayar tagihan sesuai dengan jangka waktu pembayaran yang telah diberikan (TOP).", body_style)],
            [Paragraph("b.", body_style), Paragraph("Jika terjadi gagal bayar atau <i>bad debt</i> maka Pihak Pertama berhak menyita asset dari Pihak Kedua jika diperlukan.", body_style)],
        ], colWidths=[18, 487], hAlign='LEFT')
        t_pasal8.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 1),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]))
        elements.append(t_pasal8)

        elements.append(Paragraph(f"<u><b>Pasal {9 + p_offset}</b></u>", pasal_heading_style))
        elements.append(
            Paragraph(
                f"Sistem pembayaran melalui Transfer atau buka Cek/Giro yang telah di tulis nama <b>{perusahaan}</b> "
                f"dengan Nomer Rekening sesuai yang ada pada Faktur dan Kontra Bon. Serta <b>TIDAK DIPERKENANKAN</b> membayar secara <b>TUNAI</b> kepada Salesman/Collector/Kepala Depo/ASM/BM "
                f"atau menitip pembayaran kepada Supir maupun Karyawan lainnya.",
                body_style,
            )
        )

        elements.append(Paragraph(f"<u><b>Pasal {10 + p_offset}</b></u>", pasal_heading_style))
        elements.append(KeepTogether(build_rek_block(perusahaan, rekening_an, rekening_bank, rekening_no)))

        # BAB IV ITIKAD BAIK DAN PERSELISIHAN
        elements.append(Paragraph("<b>BAB IV<br/>ITIKAD BAIK DAN PERSELISIHAN</b>", bab_heading_style))
        elements.append(Paragraph(f"<u><b>Pasal {11 + p_offset}</b></u>", pasal_heading_style))
        elements.append(Paragraph("Para pihak dengan itikad baik dan penuh tanggung jawab menjalankan tugas, hak dan kewajibannya dengan mengindahkan peraturan perundangan yang berlaku.", body_style))

        elements.append(Paragraph(f"<u><b>Pasal {12 + p_offset}</b></u>", pasal_heading_style))
        elements.append(
            Paragraph(
                f"Apabila terjadi perselisihan/sengketa diantara Para Pihak terkait dengan isi dan/atau Pelaksanaan Perjanjian ini maka perselisihan tersebut "
                f"akan di selesaikan terlebih dahulu melalui musyawarah mufakat diantara Para Pihak. Apabila dengan cara musyawarah mufakat tidak dapat dilakukan "
                f"atau tidak tercapai sesuatu penyelesaian yang baik bagi Para Pihak maka Para Pihak sepakat untuk memilih <b>{domisili_pn}</b> "
                f"sebagai satu satunya domisili hukum yang tetap bagi Para Pihak.",
                body_style,
            )
        )

        # Blok Penutup & Tanda Tangan: 2 Kolom Bersih Dilindungi KeepTogether
        direksi_approved_time = timezone.now().strftime("%d/%m/%Y")

        # Slot e-meterai di kolom tengah baris tanda tangan:
        if show_emeterai_placeholder and not for_stamping:
            # Mode Preview Sistem:
            # Tampilkan kotak panduan visual e-Meterai berbingkai biru lembut
            guide_data = [
                [Paragraph("<font size='7' color='#0369a1'><b>e-Meterai</b></font>", cell_center_style)],
                [Paragraph("<font size='6' color='#0284c7'><b>Rp 10.000</b></font>", cell_center_style)],
                [Paragraph("<font size='5' color='#64748b'>[POSISI STEMPEL]</font>", cell_center_style)],
            ]
            t_guide = Table(guide_data, colWidths=[54], rowHeights=[16, 16, 16], hAlign='CENTER')
            t_guide.setStyle(TableStyle([
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#0284c7")),
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f0f9ff")),
                ("TOPPADDING", (0, 0), (-1, -1), 0.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ]))
            meterai_slot_p = t_guide
        else:
            # Mode Download PDF / Final / Signing / Stamping EzMeterai:
            # Gunakan ruang kosong transparan berukuran identik (54x48pt) tanpa border,
            # background biru, maupun teks placeholder agar posisi tanda tangan tetap sama.
            meterai_slot_p = Spacer(54, 48)

        direksi_ttd_flowable = None
        ttd_direksi_b64 = form_data.get("ttd_direksi_image") or form_data.get("signature_direksi")
        if ttd_direksi_b64 and isinstance(ttd_direksi_b64, str) and "base64," in ttd_direksi_b64:
            try:
                raw_b64 = ttd_direksi_b64.split("base64,", 1)[1]
                img_data = base64.b64decode(raw_b64)
                img_buf = io.BytesIO(img_data)
                direksi_ttd_flowable = RLImage(img_buf, width=120, height=48)
            except Exception:
                direksi_ttd_flowable = None

        if not direksi_ttd_flowable:
            st_direksi_approved = None
            if hasattr(submission, "approval_tasks"):
                st_direksi_approved = (
                    submission.approval_tasks.filter(
                        workflow_stage__name__icontains="direksi",
                        status="approved",
                    ).first()
                    or submission.approval_tasks.filter(
                        workflow_stage__name__icontains="final",
                        status="approved",
                    ).first()
                    or submission.approval_tasks.filter(
                        workflow_stage__order__in=[4, 5],
                        status="approved",
                    ).first()
                )
            is_direksi_approved = bool(st_direksi_approved or getattr(submission, "status", "") == "approved")

            if is_direksi_approved:
                approved_time_str = (
                    timezone.localtime(st_direksi_approved.completed_at).strftime("%d/%m/%Y")
                    if st_direksi_approved and st_direksi_approved.completed_at
                    else direksi_approved_time
                )
                direksi_ttd_flowable = Paragraph(
                    "<font color='#15803d' size='7.5'><b>[DISETUJUI DIGITAL]</b></font><br/>"
                    f"<font size='6.5' color='#166534'>Direksi PT Royal Corp<br/>&bull; {approved_time_str} &bull;</font>",
                    cell_center_style,
                )
            else:
                # Fresh / draft / unapproved document: leave blank space for signature
                direksi_ttd_flowable = Spacer(1, 52)

        # Area Tanda Tangan Pihak Pertama
        direksi_mid_table = Table(
            [[direksi_ttd_flowable]],
            colWidths=[200],
            rowHeights=[50],
            hAlign='CENTER',
        )
        direksi_mid_table.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]
            )
        )

        direksi_cell_content = [
            Paragraph(f"<b>PIHAK PERTAMA</b><br/><font color='#111827'>{perusahaan}</font>", cell_center_style),
            Spacer(1, 4),
            direksi_mid_table,
            Spacer(1, 4),
            Paragraph(f"<u><b>{pihak_1_nama}</b></u>", cell_center_style),
            Paragraph(f"<font size='7' color='#475569'>{pihak_1_jabatan}</font>", cell_center_style),
        ]

        # Area Posisi Materai Tengah (Kolom 2)
        # Placeholder / Slot Visual e-Meterai Rp 10.000 tepat di tengah
        meterai_slot_table = Table(
            [[meterai_slot_p]],
            colWidths=[85],
            rowHeights=[50],
            hAlign='CENTER',
        )
        meterai_slot_table.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]
            )
        )

        meterai_cell_content = [
            Paragraph("&nbsp;<br/>&nbsp;", cell_center_style),  # Spacer sejajar dengan header PIHAK
            Spacer(1, 4),
            meterai_slot_table,
            Spacer(1, 4),
            Paragraph("&nbsp;", cell_center_style),
            Paragraph("&nbsp;", cell_center_style),
        ]

        toko_ttd_flowable = None
        ttd_toko_b64 = form_data.get("ttd_toko_image") or form_data.get("signature_toko")
        if not ttd_toko_b64 and hasattr(submission, "signing_tokens"):
            st_token = submission.signing_tokens.filter(status="signed").order_by("-signed_at").first()
            if st_token and st_token.signature_image:
                ttd_toko_b64 = st_token.signature_image

        if ttd_toko_b64 and isinstance(ttd_toko_b64, str) and "base64," in ttd_toko_b64:
            try:
                raw_b64 = ttd_toko_b64.split("base64,", 1)[1]
                img_data = base64.b64decode(raw_b64)
                img_buf = io.BytesIO(img_data)
                toko_ttd_flowable = RLImage(img_buf, width=120, height=48)
            except Exception:
                toko_ttd_flowable = None

        if not toko_ttd_flowable:
            has_toko_signed = False
            token_signed_at_str = tgl_ttd
            if hasattr(submission, "signing_tokens"):
                st_token = submission.signing_tokens.filter(status="signed").order_by("-signed_at").first()
                if st_token:
                    has_toko_signed = True
                    if st_token.signed_at:
                        token_signed_at_str = timezone.localtime(st_token.signed_at).strftime("%d/%m/%Y")

            if has_toko_signed:
                toko_ttd_content = Paragraph(
                    "<font color='#0284c7' size='7.5'><b>[TERTANDA TANGAN]</b></font><br/>"
                    f"<font size='6.5' color='#64748b'>Mitra Toko &bull; {token_signed_at_str}</font>",
                    cell_center_style,
                )
            else:
                # Fresh / draft / unsigned document: leave blank space for signature
                toko_ttd_content = Spacer(1, 50)
        else:
            toko_ttd_content = toko_ttd_flowable

        # Area Tanda Tangan Pihak Kedua (Bersih tanpa border)
        toko_mid_table = Table(
            [[toko_ttd_content]],
            colWidths=[200],
            rowHeights=[50],
            hAlign='CENTER',
        )
        toko_mid_table.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]
            )
        )

        toko_cell_content = [
            Paragraph(f"<b>PIHAK KEDUA</b><br/><font color='#111827'>{nama_toko}</font>", cell_center_style),
            Spacer(1, 4),
            toko_mid_table,
            Spacer(1, 4),
            Paragraph(f"<u><b>{nama_pemilik}</b></u>", cell_center_style),
            Paragraph("<font size='7' color='#475569'>Pemilik Toko</font>", cell_center_style),
        ]

        # Tabel Penandatanganan 3 Kolom Simetris: Pihak Pertama (207) | Posisi Materai (91) | Pihak Kedua (207) = 505pt
        sig_table_data = [
            [direksi_cell_content, meterai_cell_content, toko_cell_content]
        ]

        t_sig = Table(sig_table_data, colWidths=[207, 91, 207], hAlign='CENTER')
        t_sig.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                    ("LEFTPADDING", (0, 0), (-1, -1), 2),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                ]
            )
        )

        # Seluruh blok penutup hukum dan tanda tangan dibungkus atomik dalam KeepTogether
        closing_block = [
            Paragraph(
                "<b>DENGAN DEMIKIAN</b>, Para Pihak telah menandatangani Perjanjian ini dalam 2 (dua) rangkap yang masing-masing berlaku sebagai asli, "
                "bermeterai cukup dan berkekuatan hukum yang sama yang dapat dipergunakan secara sah sebagai bukti adanya kesepakatan diantara Para Pihak.",
                body_style,
            ),
            Spacer(1, 6),
            Paragraph(
                f"<b>{kota_ttd}, {tgl_ttd}</b>",
                body_style,
            ),
            Spacer(1, 6),
            t_sig,
        ]
        elements.append(KeepTogether(closing_block))

        doc.build(
            elements,
            onFirstPage=draw_page_header_logo,
            onLaterPages=draw_page_header_logo,
            canvasmaker=NumberedCanvas,
        )
        buffer.seek(0)
        return buffer.getvalue()

    @staticmethod
    def is_manual_contract_flow(submission) -> bool:
        """Return True when submission uses Manual / Offline contract upload flow."""
        if not submission:
            return False
        form_data = getattr(submission, "form_data", None) or {}
        alur_val = form_data.get("alur_proses_kontrak")
        if isinstance(alur_val, bool):
            return alur_val
        if isinstance(alur_val, (int, float)):
            return bool(alur_val)
        return str(alur_val or "").strip().lower() in (
            "manual_upload",
            "manual",
            "offline",
            "true",
            "1",
            "yes",
            "on",
        )

    @classmethod
    def stamp_submission(
        cls,
        submission,
        provider_name: Optional[str] = None,
        force_retry: bool = False,
        user=None,
    ):
        """
        Execute full single-stamping pipeline for a FormSubmission:
        1. Ensure or update StampedContractDocument record (status='in_progress').
        2. Generate raw SPK PDF bytes in-memory.
        3. Upload to provider (POST /v2/doc/upload).
        4. Stamp at target coordinates on the last page (POST /v1/doc/stamp).
        5. Download final stamped PDF bytes (GET /v2/doc/{id}/download).
        6. Save stamped PDF to media storage and mark status='stamped'.
        7. Audit log the execution.
        """
        # Safeguard 0: Alur Manual / Offline menggunakan dokumen kontrak fisik yang diunggah Sales Support
        if cls.is_manual_contract_flow(submission):
            logger.info(
                "Skipping e-Meterai stamping for submission #%s: manual/offline contract flow.",
                getattr(submission, "id", None),
            )
            return None

        # Safeguard: Pembubuhan e-Meterai resmi hanya diizinkan untuk pengajuan yang telah disetujui final (Approved)
        sub_status = getattr(submission, "status", "")
        if sub_status != "approved":
            logger.warning(
                "Refusing e-Meterai stamping for submission #%s: submission status is '%s' (expected 'approved')",
                getattr(submission, "id", None),
                sub_status,
            )
            raise ValueError(
                f"Pembubuhan e-Meterai hanya dapat dilakukan pada pengajuan yang berstatus 'approved' (status saat ini: '{sub_status}')."
            )

        from django_forms_workflows.models import AuditLog, StampedContractDocument

        stamped_doc, _created = StampedContractDocument.objects.get_or_create(
            submission=submission,
            defaults={
                "status": "pending",
                "provider": provider_name or getattr(settings, "EMATERAI_PROVIDER", "mock"),
            },
        )

        if stamped_doc.status == "stamped" and not force_retry and stamped_doc.stamped_file:
            logger.info("Submission #%s is already officially stamped. Skipping.", submission.id)
            return stamped_doc

        provider = cls.get_provider(provider_name)
        active_provider_name = provider.__class__.__name__

        stamped_doc.status = "in_progress"
        stamped_doc.provider = active_provider_name
        stamped_doc.error_message = ""
        stamped_doc.save(update_fields=["status", "provider", "error_message", "updated_at"])

        try:
            import time as _time_em
            _t0 = _time_em.perf_counter()
            # 0. Direct Download Recovery (Quota-Saving Check):
            # Jika dokumen ini sudah memiliki provider_document_id dari permintaan stempel sebelumnya
            # (misal karena unduhan sebelumnya terputus/timeout saat Peruri masih memproses),
            # coba unduh langsung terlebih dahulu tanpa mengunggah & memotong kuota baru.
            stamped_bytes = None
            target_page = stamped_doc.page_number or 1
            llx, lly, urx, ury = 270.64, 119.0, 324.64, 171.0
            doc_id = stamped_doc.provider_document_id or ""

            if doc_id and active_provider_name == "EzMeteraiProvider":
                logger.info(
                    "Submission #%s already has provider_document_id '%s'. Attempting direct recovery download...",
                    submission.id,
                    doc_id,
                )
                try:
                    recovered_bytes = provider.download_stamped_document(doc_id)
                    if recovered_bytes and recovered_bytes.startswith(b"%PDF") and len(recovered_bytes) > 1000:
                        logger.info(
                            "Direct recovery download succeeded for submission #%s (0 new quota consumed)!",
                            submission.id,
                        )
                        stamped_bytes = recovered_bytes
                        try:
                            _, raw_page_count = cls.generate_spk_pdf_bytes(submission, for_stamping=True)
                            target_page = raw_page_count
                            llx, lly, urx, ury = cls.get_stamping_coordinates()
                        except Exception:
                            pass
                except Exception as recovery_exc:
                    logger.warning(
                        "Direct recovery download failed for submission #%s (%s). Proceeding with fresh upload & stamping pipeline.",
                        submission.id,
                        recovery_exc,
                    )

            if not stamped_bytes:
                # 1. Generate clean SPK PDF bytes (leaving slot open for provider stamping)
                _t_pdf0 = _time_em.perf_counter()
                pdf_bytes, page_count = cls.generate_spk_pdf_bytes(submission, for_stamping=True)
                _t_pdf1 = _time_em.perf_counter()
                target_page = page_count  # Always stamp on the last page
                llx, lly, urx, ury = cls.get_stamping_coordinates(pdf_bytes=pdf_bytes)

                filename = f"spk_raw_sub_{submission.id}.pdf"

                # 2. Upload to Provider
                upload_res: UploadResult = provider.upload_document(pdf_bytes, filename)
                _t_up1 = _time_em.perf_counter()
                if not upload_res.success or not upload_res.file_key:
                    raise RuntimeError(f"Provider Upload Failed: {upload_res.message}")

                file_key = upload_res.file_key

                # 3. Request Stamping
                stamp_res: StampingResult = provider.stamp_document(
                    file_key=file_key,
                    page_number=target_page,
                    llx=llx,
                    lly=lly,
                    urx=urx,
                    ury=ury,
                )
                _t_st1 = _time_em.perf_counter()
                if not stamp_res.success:
                    raise RuntimeError(f"Provider Stamping Failed: {stamp_res.message}")

                doc_id = stamp_res.document_id or file_key

                # PERSIST EARLY: Segera rekam provider_document_id ke DB sebelum proses unduh dimulai
                stamped_doc.provider_document_id = doc_id
                stamped_doc.page_number = target_page
                stamped_doc.coordinates = {"llx": llx, "lly": lly, "urx": urx, "ury": ury}
                stamped_doc.save(update_fields=["provider_document_id", "page_number", "coordinates", "updated_at"])

                # 4. Download Stamped Document
                if stamp_res.stamped_pdf_bytes:
                    stamped_bytes = stamp_res.stamped_pdf_bytes
                else:
                    stamped_bytes = provider.download_stamped_document(doc_id)
                _t_dl1 = _time_em.perf_counter()
                logger.info(
                    "[PERF] e-Meterai sub #%s (%s): pdf_gen=%.3fs, upload=%.3fs, stamp=%.3fs, download=%.3fs",
                    submission.id,
                    active_provider_name,
                    _t_pdf1 - _t_pdf0,
                    _t_up1 - _t_pdf1,
                    _t_st1 - _t_up1,
                    _t_dl1 - _t_st1,
                )

            if not stamped_bytes or not stamped_bytes.startswith(b"%PDF") or len(stamped_bytes) <= 1000:
                raise ValueError("Downloaded file is empty or not a valid PDF")

            # 5. Save to Media Storage
            clean_filename = f"spk_stamped_{submission.id}_{int(timezone.now().timestamp())}.pdf"
            relative_storage_path = f"stamped_contracts/{clean_filename}"

            saved_path = default_storage.save(
                relative_storage_path, ContentFile(stamped_bytes)
            )

            # 6. Update Model Record
            stamped_doc.stamped_file.name = saved_path
            stamped_doc.file_name = clean_filename
            stamped_doc.file_size = len(stamped_bytes)
            stamped_doc.provider_document_id = doc_id
            stamped_doc.page_number = target_page
            stamped_doc.coordinates = {"llx": llx, "lly": lly, "urx": urx, "ury": ury}
            stamped_doc.status = "stamped"
            stamped_doc.stamped_at = timezone.now()
            stamped_doc.error_message = ""
            stamped_doc.save()

            # 7. Record Audit Log
            AuditLog.objects.create(
                action="update",
                object_type="FormSubmission",
                object_id=submission.id,
                user=user if (user and user.is_authenticated) else None,
                changes={
                    "event": "ematerai_stamped_success",
                    "provider": active_provider_name,
                    "document_id": doc_id,
                    "page": target_page,
                    "file_path": saved_path,
                },
                comments=f"e-Meterai resmi berhasil dibubuhkan via {active_provider_name}.",
            )

            logger.info(
                "Successfully stamped e-Meterai on submission #%s (saved to %s, total=%.3fs)",
                submission.id,
                saved_path,
                _time_em.perf_counter() - _t0,
            )

            # Trigger 3: Send final SPK approved notifications with PDF attachment (Submitter, Sales Support, Store Owner)
            try:
                if getattr(submission.form_definition, "slug", "") == "permohonan-kontrak":
                    from django_forms_workflows.services.contract_notification_service import (
                        dispatch_final_spk_approved_async,
                    )
                    dispatch_final_spk_approved_async(submission, saved_path)
            except Exception as _final_notif_err:
                logger.warning("Could not dispatch final SPK approved notifications: %s", _final_notif_err)

            return stamped_doc

        except Exception as exc:
            err_msg = str(exc)
            logger.error("e-Meterai stamping failed for submission #%s: %s", submission.id, err_msg)
            stamped_doc.status = "failed"
            stamped_doc.error_message = err_msg
            stamped_doc.save(update_fields=["status", "error_message", "updated_at"])

            try:
                AuditLog.objects.create(
                    action="update",
                    object_type="FormSubmission",
                    object_id=submission.id,
                    user=user if (user and user.is_authenticated) else None,
                    changes={
                        "event": "ematerai_stamped_failed",
                        "provider": active_provider_name,
                        "error": err_msg,
                    },
                    comments=f"Gagal membubuhkan e-Meterai: {err_msg}",
                )
            except Exception:
                pass

            return stamped_doc

    @classmethod
    def stamp_submission_async(
        cls,
        submission_id: int,
        provider_name: Optional[str] = None,
        force_retry: bool = False,
        user_id: Optional[int] = None,
    ) -> None:
        """
        Execute stamping in a background daemon thread so HTTP response is returned immediately.
        Ensures all database connections opened in the thread are safely closed upon completion.
        """
        def _worker():
            from django.contrib.auth import get_user_model
            from django.db import connections
            from django_forms_workflows.models import FormSubmission

            try:
                submission = FormSubmission.objects.filter(id=submission_id).first()
                if not submission:
                    return

                if cls.is_manual_contract_flow(submission):
                    logger.info(
                        "Skipping async e-Meterai worker for submission #%s: manual/offline contract flow.",
                        submission_id,
                    )
                    return

                user = None
                if user_id:
                    user = get_user_model().objects.filter(id=user_id).first()

                cls.stamp_submission(
                    submission=submission,
                    provider_name=provider_name,
                    force_retry=force_retry,
                    user=user,
                )
            except Exception as e:
                logger.error("Error in async e-meterai worker for sub #%s: %s", submission_id, e, exc_info=True)
            finally:
                connections.close_all()

        thread = threading.Thread(
            target=_worker,
            name=f"ematerai-async-sub-{submission_id}",
            daemon=True,
        )
        thread.start()
