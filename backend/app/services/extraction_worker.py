from typing import Any

from app.extraction.ocr_engine import extract_text_from_image, tesseract_ocr
from app.extraction.pdf_extractor import extract_pdf_text


def extract_pdf_in_process(pdf_data: bytes) -> dict[str, Any]:
	"""Extract a PDF in the dedicated RQ worker process."""
	return extract_pdf_text(pdf_data)


def extract_image_in_process(image_data: bytes) -> str:
	"""Run image OCR in the dedicated RQ worker process."""
	return extract_text_from_image(image_data, tesseract_ocr)
