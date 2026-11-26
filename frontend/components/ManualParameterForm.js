"use client";

import { useState } from "react";
import styles from "./ReportInsights.module.css";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const MANUAL_PARAMETERS = [
  { parameter: "pH", unit: "", step: "any" },
  { parameter: "TDS", unit: "mg/L", step: "any" },
  { parameter: "Turbidity", unit: "NTU", step: "any" },
  { parameter: "Total Hardness", unit: "mg/L", step: "any" },
  { parameter: "Chloride", unit: "mg/L", step: "any" },
  { parameter: "Fluoride", unit: "mg/L", step: "any" },
  { parameter: "Nitrate", unit: "mg/L", step: "any" },
  { parameter: "Iron", unit: "mg/L", step: "any" },
];

export default function ManualParameterForm({ onAnalysis, onComplete }) {
  const [values, setValues] = useState(() =>
    Object.fromEntries(MANUAL_PARAMETERS.map(({ parameter }) => [parameter, ""])),
  );
  const [error, setError] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);

  async function handleSubmit(event) {
    event.preventDefault();
    setError("");

    const parameters = MANUAL_PARAMETERS
      .filter(({ parameter }) => values[parameter].trim() !== "")
      .map(({ parameter, unit }) => ({
        parameter,
        value: Number(values[parameter]),
        unit,
      }));

    if (parameters.length < 3) {
      setError("Enter at least 3 water quality parameters.");
      return;
    }

    setIsSubmitting(true);
    try {
      const response = await fetch(`${API_BASE_URL}/api/analysis/analyze`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ parameters }),
      });
      const payload = await response.json();
      if (!response.ok) {
        const detail = Array.isArray(payload.detail)
          ? payload.detail.map((issue) => issue.msg).join("; ")
          : payload.detail;
        throw new Error(detail || `Analysis failed (${response.status}).`);
      }
      onAnalysis(payload);
      onComplete?.();
    } catch (requestError) {
      setError(requestError instanceof Error
        ? requestError.message
        : "Could not analyze the entered measurements.");
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <section aria-label="Enter water quality measurements" className={styles.manualEntry}>
      <div>
        <span className={styles.pillTag}>MANUAL WATER ANALYSIS</span>
        <h2 className={styles.actionPlanTitle}>Enter Standard Water Quality Measurements</h2>
        <p className={styles.intro}>
          Enter at least 3 laboratory test figures below to generate an instant potability assessment, 3D molecular simulation, and filtration recommendations.
        </p>
      </div>
      <form className={styles.manualForm} onSubmit={handleSubmit}>
        {MANUAL_PARAMETERS.map(({ parameter, unit, step }) => (
          <label
            className={styles.manualField}
            htmlFor={`manual-${parameter.toLowerCase().replace(/\s+/g, "-")}`}
            key={parameter}
          >
            <span>{parameter}{unit ? ` (${unit})` : ""}</span>
            <input
              id={`manual-${parameter.toLowerCase().replace(/\s+/g, "-")}`}
              name={parameter}
              onChange={(event) => setValues((previous) => ({ ...previous, [parameter]: event.target.value }))}
              step={step}
              type="number"
              value={values[parameter]}
            />
          </label>
        ))}
        <button className={styles.btnPrimary} disabled={isSubmitting} type="submit">
          {isSubmitting ? "Evaluating measurements…" : "Evaluate measurements"}
        </button>
      </form>
      {error ? <p aria-live="polite" className={styles.error} role="alert">{error}</p> : null}
    </section>
  );
}
