from collections.abc import Callable
from importlib import import_module
from io import BytesIO
import os
from pathlib import Path
import re
import shutil

import fitz

from app.config.settings import settings
from app.extraction.upload_validation import (
	validate_image_dimensions,
	validate_pdf_document,
)


class OCRUnavailableError(RuntimeError):
	"""Raised when no OCR provider has been configured."""


class OCRTimeoutError(TimeoutError):
	"""Raised when OCR exceeds its configured execution time."""


OCRProvider = Callable[[bytes], str]


def _find_tesseract_binary() -> str | None:
	"""Locate tesseract executable from settings, PATH, or standard installation paths."""
	if settings.ocr_tesseract_cmd and os.path.exists(settings.ocr_tesseract_cmd):
		return settings.ocr_tesseract_cmd
	which_cmd = shutil.which("tesseract")
	if which_cmd:
		return which_cmd
	local_app_data = os.environ.get("LOCALAPPDATA", "")
	candidate_paths = [
		r"C:\Program Files\Tesseract-OCR\tesseract.exe",
		r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
		os.path.join(local_app_data, "Programs", "Tesseract-OCR", "tesseract.exe") if local_app_data else None,
	]
	for candidate in candidate_paths:
		if candidate and os.path.exists(candidate):
			return candidate
	return None


def tesseract_ocr(image_data: bytes) -> str:
	"""Recognize text from an image using the configured Tesseract installation."""
	try:
		image_module = import_module("PIL.Image")
		image_draw = import_module("PIL.ImageDraw")
		pytesseract = import_module("pytesseract")
	except ImportError as error:
		raise OCRUnavailableError(
			"OCR dependencies are missing. Install the backend requirements "
			"including Pillow and pytesseract."
		) from error

	tesseract_bin = _find_tesseract_binary()
	if tesseract_bin:
		pytesseract.pytesseract.tesseract_cmd = tesseract_bin

	try:
		with image_module.open(BytesIO(image_data)) as image:
			validate_image_dimensions(*image.size)
			try:
				image.load()
			except (image_module.UnidentifiedImageError, OSError) as error:
				raise ValueError("The uploaded image is not readable") from error
			ocr_image = image.convert("L")
			width, height = ocr_image.size
			pixels = ocr_image.tobytes()
			line_rows = [
				y
				for y in range(height)
				if sum(1 for value in pixels[y * width : (y + 1) * width] if value < 128)
				>= width * 0.7
			]
			if len(line_rows) >= 3:
				draw = image_draw.Draw(ocr_image)
				for y in line_rows:
					draw.line((0, max(0, y - 1), width - 1, min(height - 1, y + 1)), fill=255)

			scale = min(4, 5000 / max(width, height))
			if scale > 1:
				ocr_image = ocr_image.resize(
					(round(width * scale), round(height * scale)),
					image_module.Resampling.LANCZOS,
				)
			# PSM 11 is useful for sparse text, but can separate table columns.
			# Compare it with PSM 6, which treats the page as a uniform text block,
			# and keep the pass that recognises more AquaCheck parameter labels.
			psm11_text = pytesseract.image_to_string(
				ocr_image,
				lang=settings.ocr_language,
				config="--oem 3 --psm 11",
				timeout=settings.ocr_timeout_seconds,
			)
			psm6_text = pytesseract.image_to_string(
				ocr_image,
				lang=settings.ocr_language,
				config="--oem 3 --psm 6",
				timeout=settings.ocr_timeout_seconds,
			)
			parameter_labels = (
				r"(?<![A-Za-z])pH(?![A-Za-z])",
				r"(?<![A-Za-z])TDS(?![A-Za-z])",
				r"turbidity",
				r"total\\s+hardness",
				r"chloride",
				r"fluoride",
				r"nitrate",
				r"iron",
			)
			def recognized_parameter_count(candidate: str) -> int:
				return sum(
					1
					for pattern in parameter_labels
					if re.search(pattern, candidate, re.IGNORECASE)
				)
			text = (
				psm6_text
				if recognized_parameter_count(psm6_text)
				> recognized_parameter_count(psm11_text)
				else psm11_text
			)
			config = "--oem 3 --psm 11"
			if re.search(r"(?<![A-Za-z])pH(?![A-Za-z])", text, re.IGNORECASE) is None:
				label_column = ocr_image.crop(
					(
						0,
						0,
						round(ocr_image.width * 0.65),
						round(ocr_image.height * 0.3),
					)
				)
				label_text = pytesseract.image_to_string(
					label_column,
					lang=settings.ocr_language,
					config=config,
					timeout=settings.ocr_timeout_seconds,
				)
				if re.search(r"^\s*pH\s*$", label_text, re.IGNORECASE | re.MULTILINE):
					text = f"pH\n{text}"
			if len(line_rows) >= 3:
				line_bands: list[list[int]] = []
				for y in line_rows:
					if not line_bands or y > line_bands[-1][-1] + 1:
						line_bands.append([y])
					else:
						line_bands[-1].append(y)
				boundaries = [round(sum(band) / len(band)) for band in line_bands]
				scale_y = ocr_image.height / height
				table_rows = []
				for top, bottom in zip(boundaries, boundaries[1:]):
					if not 24 <= bottom - top <= 80:
						continue
					row_top = round((top + 2) * scale_y)
					row_bottom = round((bottom - 1) * scale_y)
					row_crop = ocr_image.crop(
						(
							0,
							row_top,
							ocr_image.width,
							row_bottom,
						)
					)
					row_text = pytesseract.image_to_string(
						row_crop,
						lang=settings.ocr_language,
						config="--oem 3 --psm 6",
						timeout=settings.ocr_timeout_seconds,
					).strip()
					if re.search(
						r"\bend[^\w\d+-]{0,4}(?:\r?\n[^\w\d+-]{0,4})?(?:\d|[.,]\d|nd\b|nr\b)",
						row_text,
						re.IGNORECASE,
					) is None:
						extended_crop = ocr_image.crop(
							(
								0,
								row_top,
								ocr_image.width,
								min(ocr_image.height, round((bottom + 8) * scale_y)),
							)
						)
						extended_text = pytesseract.image_to_string(
							extended_crop,
							lang=settings.ocr_language,
							config="--oem 3 --psm 6",
							timeout=settings.ocr_timeout_seconds,
						).strip()
						if extended_text:
							row_text = extended_text
					end_result = re.search(
						r"\bend[^\w\d+-]{0,4}(?:\r?\n[^\w\d+-]{0,4})?(?:([-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+))\b|(nd|nr)\b)",
						row_text,
						re.IGNORECASE,
					)
					end_number = end_result.group(1) if end_result is not None else None
					refine_value = (
						end_result is None
						and re.search(r"\braw\b", row_text, re.IGNORECASE) is not None
					) or (
						end_number is not None
						and len(re.sub(r"\D", "", end_number)) >= 3
					)
					if refine_value:
						value_crop = ocr_image.crop(
							(
								round(ocr_image.width * 0.72),
								row_top,
								ocr_image.width,
								min(ocr_image.height, round((bottom + 8) * scale_y)),
							)
						)
						value_text = pytesseract.image_to_string(
							value_crop,
							lang=settings.ocr_language,
							config="--oem 3 --psm 11 -c tessedit_char_whitelist=0123456789.,NDNR",
							timeout=settings.ocr_timeout_seconds,
						)
						value_tokens = re.findall(
							r"(?<![A-Za-z0-9])(?:[-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+)|ND|NR)(?![A-Za-z0-9])",
							value_text,
							re.IGNORECASE,
						)
						if len(value_tokens) >= 2:
							if end_result is None:
								row_text = f"{row_text}\nEnd\n{value_tokens[1]}"
							else:
								row_text = (
									row_text[: end_result.start(1)]
									+ value_tokens[1]
									+ row_text[end_result.end(1) :]
								)
					if row_text:
						table_rows.append(row_text)
				if table_rows:
					table_text = "\n\n".join(table_rows)
					text = f"{table_text}\n\n{text}"
			return text
	except (image_module.UnidentifiedImageError, OSError) as error:
		raise ValueError("The uploaded image is not readable") from error
	except pytesseract.pytesseract.TesseractNotFoundError as error:
		raise OCRUnavailableError(
			"Tesseract was not found. Install Tesseract OCR or set OCR_TESSERACT_CMD "
			"to its executable path."
		) from error
	except pytesseract.pytesseract.TesseractError as error:
		raise OCRUnavailableError(
			f"Tesseract OCR failed. Check OCR_LANGUAGE and installed language data: {error}"
		) from error
	except RuntimeError as error:
		if "timeout" in str(error).lower():
			raise OCRTimeoutError("Tesseract OCR exceeded its configured time limit.") from error
		raise OCRUnavailableError(f"Tesseract OCR failed: {error}") from error


def extract_text_from_image(image_data: bytes, provider: OCRProvider | None = None) -> str:
	"""OCR provider boundary for image or rendered scanned-PDF page bytes."""
	if not image_data:
		raise ValueError("Image data is empty")
	if provider is None:
		raise OCRUnavailableError("OCR is not configured. Connect Tesseract or EasyOCR to extract text.")
	return provider(image_data)


def extract_text_from_scanned_pdf(
	pdf_data: bytes,
	provider: OCRProvider = tesseract_ocr,
) -> dict[str, object]:
	"""Render each scanned PDF page and pass it to the configured OCR provider."""
	if not pdf_data:
		raise ValueError("PDF data is empty")

	try:
		document = fitz.open(stream=pdf_data, filetype="pdf")
	except (fitz.FileDataError, ValueError) as error:
		raise ValueError("The uploaded data is not a readable PDF") from error

	with document:
		validate_pdf_document(document)
		pages = [
			extract_text_from_image(
				page.get_pixmap(dpi=settings.ocr_dpi).tobytes("png"),
				provider,
			)
			for page in document
		]
	return {"extracted_text": "\n\n".join(pages), "page_count": len(pages), "pages": pages}
