import re


_PARAMETER_ALIASES = {
	"pH": ("pH",),
	"TDS": (
		"TDS",
		"total dissolved solids",
		"dissolved solids",
		"issolved",
		"solids",
	),
	"Turbidity": ("turbidity",),
	"Total Hardness": ("total hardness", "hardness"),
	"Chloride": ("chloride", "cl-", "cl"),
	"Fluoride": ("fluoride", "fluor ide", "f-", "f"),
	"Nitrate": ("nitrate", "itrate", "no3", "no₃"),
	"Iron": ("iron", "fe"),
	"Sulphate": ("sulphate", "sulfate"),
	"Cadmium": ("cadmium",),
	"Arsenic": ("arsenic", "senic"),
	"Lead": ("lead",),
	"Copper": ("copper", "as cu"),
	"Total Coliform": ("total coliform", "coliform"),
	"Residual Chlorine": ("total residual chlorine", "residual chlorine", "total residual", "chlorine"),
}
_NUMBER_PATTERN = r"([-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+))"
_NUMBER_RE = re.compile(_NUMBER_PATTERN)
_RESULT_PATTERN = rf"(?:{_NUMBER_PATTERN}|(ND|NR))"
_END_RESULT_PATTERN = re.compile(
	rf"\bend[^\w\d+-]{{0,4}}(?:\r?\n[^\w\d+-]{{0,4}})?{_RESULT_PATTERN}",
	re.IGNORECASE,
)
_UNIT_PATTERN = r"\s*(mg\s*/\s*L|µg\s*/\s*L|μg\s*/\s*L|ug\s*/\s*L|mg\s*/\s*dL|ppm|NTU)?"
_TABLE_HEADER = (
	"parameter",
	"unit",
	"standard (limit)",
	"min",
	"avg",
	"max",
	"status",
)
_RESULT_TABLE_HEADER = ("parameter", "unit", "result", "reference min", "reference max")


def parse_parameters(text: str) -> list[dict[str, float | str | None]]:
	"""Parse explicitly labelled numeric values; absent values are omitted."""
	if not text:
		return []

	lines = [line.strip() for line in text.splitlines()]
	inline_rows = _parse_inline_result_rows(lines)
	if inline_rows:
		return inline_rows
	observed_table_parameters = _parse_observed_result_table(lines)
	if observed_table_parameters:
		return observed_table_parameters
	delimited_rows = [line.split("|") for line in lines if "|" in line]
	if delimited_rows:
		header_index = next(
			(
				index
				for index, cells in enumerate(delimited_rows)
				if len(cells) >= 2
				and cells[0].strip().casefold() in {"parameter", "name", "analyte"}
			),
			None,
		)
		if header_index is not None:
			headers = [cell.strip().casefold() for cell in delimited_rows[header_index]]
			value_index = next(
				(
					index
					for index, header in enumerate(headers)
					if header in {"avg", "average", "result", "value", "reading"}
				),
				None,
			)
			if value_index is not None:
				table_parameters: list[dict[str, float | str | None]] = []
				for cells in delimited_rows[header_index + 1 :]:
					if len(cells) <= value_index:
						continue
					row_name = cells[0].strip().casefold()
					canonical_name = next(
						(
							name
							for name, aliases in _PARAMETER_ALIASES.items()
							if any(
								row_name == alias.casefold()
								or row_name.startswith(alias.casefold() + " (")
								for alias in aliases
							)
						),
						None,
					)
					value_match = re.fullmatch(_RESULT_PATTERN, cells[value_index].strip(), re.IGNORECASE)
					if canonical_name is None or value_match is None:
						continue
					unit_index = next(
						(index for index, header in enumerate(headers) if header == "unit"),
						None,
					)
					unit = (
						re.sub(r"\s+", "", cells[unit_index].strip())
						if unit_index is not None and len(cells) > unit_index
						else ""
					)
					if unit == "-":
						unit = ""
					row: dict[str, float | str | None] = {
						"parameter": canonical_name,
						"value": (
							float(value_match.group(1).replace(",", "."))
							if value_match.group(1) is not None
							else None
						),
						"unit": unit,
					}
					if value_match.group(2) is not None:
						row["reported_value"] = value_match.group(2).upper()
					table_parameters.append(row)
				if table_parameters:
					return table_parameters

	raw_end_parameters = _parse_raw_end_rows(text)
	if raw_end_parameters:
		return raw_end_parameters

	header_start = next(
		(
			index
			for index in range(len(lines) - len(_TABLE_HEADER) + 1)
			if tuple(line.casefold() for line in lines[index : index + len(_TABLE_HEADER)])
			== _TABLE_HEADER
		),
		None,
	)
	if header_start is not None:
		table_parameters: list[dict[str, float | str | None]] = []
		for index in range(header_start + len(_TABLE_HEADER), len(lines) - 4):
			row_name = lines[index].casefold()
			canonical_name = next(
				(
					name
					for name, aliases in _PARAMETER_ALIASES.items()
					if any(
						row_name == alias.casefold()
						or row_name.startswith(alias.casefold() + " (")
						for alias in aliases
					)
				),
				None,
			)
			if canonical_name is None:
				continue

			average = lines[index + 4]
			average_match = re.fullmatch(_RESULT_PATTERN, average, re.IGNORECASE)
			if average_match is None:
				continue
			unit = "" if lines[index + 1] == "-" else re.sub(r"\s+", "", lines[index + 1])
			row: dict[str, float | str | None] = {
				"parameter": canonical_name,
				"value": (
					float(average_match.group(1).replace(",", "."))
					if average_match.group(1) is not None
					else None
				),
				"unit": unit,
			}
			if average_match.group(2) is not None:
				row["reported_value"] = average_match.group(2).upper()
			table_parameters.append(row)
		if table_parameters:
			return table_parameters

	result_header_start = next(
		(
			index
			for index in range(len(lines) - len(_RESULT_TABLE_HEADER) + 1)
			if tuple(line.casefold() for line in lines[index : index + len(_RESULT_TABLE_HEADER)])
			== _RESULT_TABLE_HEADER
		),
		None,
	)
	if result_header_start is not None:
		table_lines = [line for line in lines[result_header_start + len(_RESULT_TABLE_HEADER) :] if line]
		table_parameters: list[dict[str, float | str | None]] = []
		for index, row_name in enumerate(table_lines):
			canonical_name = next(
				(
					name
					for name, aliases in _PARAMETER_ALIASES.items()
					if any(
						row_name.casefold() == alias.casefold()
						or row_name.casefold().startswith(alias.casefold() + " (")
						for alias in aliases
					)
				),
				None,
			)
			if canonical_name is None or index + 3 >= len(table_lines):
				continue

			unit, result = table_lines[index + 1 : index + 3]
			value_match = re.fullmatch(_RESULT_PATTERN, result, re.IGNORECASE)
			if value_match is None:
				continue
			row: dict[str, float | str | None] = {
				"parameter": canonical_name,
				"value": (
					float(value_match.group(1).replace(",", "."))
					if value_match.group(1) is not None
					else None
				),
				"unit": "" if unit == "-" else re.sub(r"\s+", "", unit),
			}
			if value_match.group(2) is not None:
				row["reported_value"] = value_match.group(2).upper()
			table_parameters.append(row)
		if table_parameters:
			return table_parameters

	found: list[dict[str, float | str | None]] = []
	for canonical_name, aliases in _PARAMETER_ALIASES.items():
		for alias in aliases:
			pattern = re.compile(
				rf"(?<![A-Za-z]){re.escape(alias)}(?![A-Za-z])"
				rf"(?:\s*[:=|]\s*|\s+-\s+)?\s*"
				rf"{_RESULT_PATTERN}{_UNIT_PATTERN}",
				re.IGNORECASE,
			)
			match = pattern.search(text)
			if match:
				unit = re.sub(r"\s+", "", match.group(3) or "")
				row: dict[str, float | str | None] = {
					"parameter": canonical_name,
					"value": (
						float(match.group(1).replace(",", "."))
						if match.group(1) is not None
						else None
					),
					"unit": unit,
				}
				if match.group(2) is not None:
					row["reported_value"] = match.group(2).upper()
				found.append(row)
				break
	return found




def _parse_inline_result_rows(
	lines: list[str],
) -> list[dict[str, float | str | None]]:
	"""Parse OCR lines where each lab-table row is recognized as one text line."""
	rows: list[dict[str, float | str | None]] = []
	seen: set[str] = set()
	aliases = sorted(
		(
			(alias, canonical_name)
			for canonical_name, names in _PARAMETER_ALIASES.items()
			for alias in names
			),
		key=lambda item: len(item[0]),
		reverse=True,
	)
	for line in lines:
		if not line:
			continue
		for alias, canonical_name in aliases:
			match = re.match(
				rf"^\\s*{re.escape(alias)}(?![A-Za-z])\\s*[:=|]?\\s*(.*)$",
				line,
				re.IGNORECASE,
			)
			if match is None or canonical_name in seen:
				continue
			remainder = match.group(1)
			unit_match = re.match(
				r"^(mg\\s*/\\s*L|µg\\s*/\\s*L|μg\\s*/\\s*L|ug\\s*/\\s*L|NTU|ppm)\\b\\s*",
				remainder,
				re.IGNORECASE,
			)
			unit = re.sub(r"\\s+", "", unit_match.group(1)) if unit_match else ""
			if unit_match:
				remainder = remainder[unit_match.end():]
			else:
				remainder = re.sub(r"^[-–—]\\s*", "", remainder)
			value_match = re.match(_RESULT_PATTERN, remainder, re.IGNORECASE)
			if value_match is None:
				continue
			value = (
				float(value_match.group(1).replace(",", "."))
				if value_match.group(1) is not None
				else None
			)
			row: dict[str, float | str | None] = {
				"parameter": canonical_name,
				"value": value,
				"unit": unit,
			}
			if value_match.group(2) is not None:
				row["reported_value"] = value_match.group(2).upper()
			rows.append(row)
			seen.add(canonical_name)
			break
	return rows


def _parse_observed_result_table(
	lines: list[str],
) -> list[dict[str, float | str | None]]:
	"""Parse vertically extracted Parameter / Unit / Observed Result / Reference Range tables."""
	normalized = [line.strip() for line in lines if line.strip()]
	header_index = next(
		(
			index
			for index in range(len(normalized) - 3)
			if tuple(value.casefold() for value in normalized[index : index + 4])
			== ("parameter", "unit", "observed result", "reference range")
		),
		None,
	)
	if header_index is None:
		return []

	rows: list[dict[str, float | str | None]] = []
	index = header_index + 4
	while index + 3 < len(normalized):
		row_name = normalized[index].casefold()
		canonical_name = next(
			(
				name
				for name, aliases in _PARAMETER_ALIASES.items()
				if any(
					row_name == alias.casefold()
					or row_name.startswith(alias.casefold() + " (")
					for alias in aliases
				)
			),
			None,
		)
		if canonical_name is None:
			index += 1
			continue

		unit = normalized[index + 1]
		observed_result = normalized[index + 2]
		value_match = re.fullmatch(_RESULT_PATTERN, observed_result, re.IGNORECASE)
		if value_match is None:
			index += 1
			continue

		row: dict[str, float | str | None] = {
			"parameter": canonical_name,
			"value": (
				float(value_match.group(1).replace(",", "."))
				if value_match.group(1) is not None
				else None
			),
			"unit": "" if unit == "-" else re.sub(r"\\s+", "", unit),
		}
		if value_match.group(2) is not None:
			row["reported_value"] = value_match.group(2).upper()
		rows.append(row)
		index += 4

	return rows

def _parse_raw_end_rows(text: str) -> list[dict[str, float | str | None]]:
	"""Parse OCR'd tables where each parameter has separate Raw and End readings."""
	label_matches: list[tuple[int, int, str]] = []
	for canonical_name, aliases in _PARAMETER_ALIASES.items():
		for alias in aliases:
			alias_pattern = r"\s+".join(re.escape(part) for part in alias.split())
			pattern = re.compile(
				rf"(?<![A-Za-z]){alias_pattern}(?![A-Za-z])",
				re.IGNORECASE,
			)
			label_matches.extend(
				(match.start(), match.end(), canonical_name)
				for match in pattern.finditer(text)
			)

	label_matches.sort()
	rows: list[dict[str, float | str | None]] = []
	seen: set[str] = set()
	for index, (start, end, canonical_name) in enumerate(label_matches):
		if canonical_name in seen:
			continue
		next_label = next(
			(
				match_start
				for match_start, _, next_name in label_matches[index + 1 :]
				if next_name != canonical_name
			),
			len(text),
		)
		row_text = text[end:next_label]
		row_context = row_text[:120]
		end_match = _END_RESULT_PATTERN.search(row_context)
		if end_match is not None:
			value_text = end_match.group(1)
			reported_value = end_match.group(2)
		else:
			raw_marker = re.search(r"\braw\b", row_context, re.IGNORECASE)
			raw_values = (
				list(re.finditer(_RESULT_PATTERN, row_context[raw_marker.end() :], re.IGNORECASE))
				if raw_marker is not None
				else []
			)
			raw_result = raw_values[-1] if raw_values else None
			value_text = raw_result.group(1) if raw_result is not None else None
			reported_value = raw_result.group(2) if raw_result is not None else None

		if value_text is None and reported_value is None:
			previous_label_end = next(
				(
					previous_end
					for _, previous_end, previous_name in reversed(label_matches[:index])
					if previous_name != canonical_name
				),
				0,
			)
			previous_context = text[max(previous_label_end, start - 120) : start]
			previous_end_matches = list(_END_RESULT_PATTERN.finditer(previous_context))
			if previous_end_matches:
				previous_result = previous_end_matches[-1]
				value_text = previous_result.group(1)
				reported_value = previous_result.group(2)

		if value_text is None and reported_value is None:
			continue
		row: dict[str, float | str | None] = {
			"parameter": canonical_name,
			"value": float(value_text.replace(",", ".")) if value_text is not None else None,
			"unit": "",
		}
		if reported_value is not None:
			row["reported_value"] = reported_value.upper()
		rows.append(row)
		seen.add(canonical_name)
	return rows
