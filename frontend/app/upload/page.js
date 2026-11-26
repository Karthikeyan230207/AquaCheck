"use client";

import Link from "next/link";
import dynamic from "next/dynamic";
import { useEffect, useState } from "react";
import { FileText, Upload as UploadIcon } from "lucide-react";
import ManualParameterForm from "../../components/ManualParameterForm";
import AppShell from "../../components/AppShell";
import { useAuth } from "../../hooks/useAuth";
import styles from "./upload.module.css";

const ReportInsights = dynamic(() => import("../../components/ReportInsights"), {
  ssr: false,
  loading: () => <p className={styles.processing} role="status">Preparing your analysis…</p>,
});

const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const GUEST_ANALYSIS_LIMIT = 2;
const GUEST_ANALYSIS_COUNT_KEY = "aquacheck.guest-analysis-count.v1";
const LEGACY_GUEST_TRIAL_KEY = "aquacheck.guest-analysis-used.v1";

async function requestJson(url, options, connectionError) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error(connectionError);
  }

  const responseText = await response.text();
  let payload;
  try {
    payload = JSON.parse(responseText);
  } catch {
    throw new Error(
      response.ok
        ? "The API returned an unreadable response."
        : `The API request failed (${response.status}).`,
    );
  }

  if (!response.ok) {
    const detail = Array.isArray(payload.detail)
      ? payload.detail.map((issue) => issue.msg).join("; ")
      : payload.detail;
    throw new Error(detail || `The API request failed (${response.status}).`);
  }
  return payload;
}

export default function UploadPage() {
  const {
    user,
    accessToken,
    loading: authLoading,
    error: authError,
  } = useAuth();
  const [file, setFile] = useState(null);
  const [result, setResult] = useState(null);
  const [manualAnalysis, setManualAnalysis] = useState(null);
  const [error, setError] = useState("");
  const [savedReportId, setSavedReportId] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [processingMessage, setProcessingMessage] = useState("");
  const [guestAnalysesUsed, setGuestAnalysesUsed] = useState(0);
  const [trialStatusReady, setTrialStatusReady] = useState(false);
  const [trialStorageError, setTrialStorageError] = useState("");

  useEffect(() => {
    let mounted = true;
    Promise.resolve().then(() => {
      try {
        const savedCount = window.localStorage.getItem(GUEST_ANALYSIS_COUNT_KEY);
        const count = savedCount === null
          ? window.localStorage.getItem(LEGACY_GUEST_TRIAL_KEY) === "true"
            ? 1
            : 0
          : Number(savedCount);
        if (mounted) {
          setGuestAnalysesUsed(
            Number.isInteger(count) && count >= 0
              ? Math.min(count, GUEST_ANALYSIS_LIMIT)
              : GUEST_ANALYSIS_LIMIT,
          );
        }
      } catch {
        if (mounted) {
          setTrialStorageError(
            "Your browser could not save trial status. Enable browser storage or sign in to continue.",
          );
        }
      } finally {
        if (mounted) setTrialStatusReady(true);
      }
    });
    return () => {
      mounted = false;
    };
  }, []);

  const guestLocked =
    trialStatusReady &&
    !authLoading &&
    !user &&
    (guestAnalysesUsed >= GUEST_ANALYSIS_LIMIT || Boolean(trialStorageError));
  const submissionDisabled =
    isSubmitting ||
    authLoading ||
    !trialStatusReady ||
    (!user &&
      (guestAnalysesUsed >= GUEST_ANALYSIS_LIMIT || Boolean(trialStorageError)));
  const canUseManualAnalysis =
    !authLoading &&
    (Boolean(user) || (trialStatusReady && !guestLocked));

  function recordGuestAnalysis() {
    if (user) return;
    const nextCount = Math.min(guestAnalysesUsed + 1, GUEST_ANALYSIS_LIMIT);
    setGuestAnalysesUsed(nextCount);
    try {
      window.localStorage.setItem(GUEST_ANALYSIS_COUNT_KEY, String(nextCount));
    } catch {
      setTrialStorageError(
        "Your browser could not save trial status. Sign in to continue using AquaCheck.",
      );
    }
  }

  function selectFile(selectedFile) {
    if (!selectedFile) return;
    if (!/\.(pdf|jpe?g|png)$/i.test(selectedFile.name)) {
      setFile(null);
      setResult(null);
      setSavedReportId("");
      setError("Choose a PDF, JPG, JPEG, or PNG water report.");
      return;
    }
    setFile(selectedFile);
    setError("");
    setSavedReportId("");
    setResult(null);
  }

  async function handleSubmit(event) {
    event.preventDefault();
    if (submissionDisabled) return;
    if (!file) {
      setError("Choose a PDF or image report to analyze.");
      return;
    }

    setError("");
    setSavedReportId("");
    setResult(null);
    setIsSubmitting(true);
    setProcessingMessage("Uploading your report…");

    try {
      const formData = new FormData();
      formData.append("file", file);
      const headers = accessToken
        ? { Authorization: `Bearer ${accessToken}` }
        : undefined;
      const job = await requestJson(
        `${API_BASE_URL}/api/reports/analyze`,
        {
          method: "POST",
          headers,
          body: formData,
        },
        `Could not connect to the analysis service at ${API_BASE_URL}. Check that the backend is running and try again.`,
      );

      if (!job.job_id) {
        throw new Error("The analysis service did not return a job ID.");
      }

      let completedJob = job.status === "completed" ? job.result : null;
      if (job.status === "completed" && !completedJob) {
        throw new Error("The analysis job completed without returning a result.");
      }
      while (!completedJob) {
        await new Promise((resolve) => setTimeout(resolve, 800));
        const status = await requestJson(
          `${API_BASE_URL}/api/reports/jobs/${encodeURIComponent(job.job_id)}`,
          { headers },
          "The connection to the analysis service was interrupted while waiting for the result.",
        );

        if (status.status === "failed") {
          throw new Error(status.error || "The report could not be analyzed.");
        }
        if (status.status === "completed") {
          completedJob = status.result;
          if (!completedJob) {
            throw new Error("The analysis job completed without returning a result.");
          }
          break;
        }
        if (status.status !== "queued" && status.status !== "processing") {
          throw new Error("The analysis service returned an unknown job status.");
        }
        setProcessingMessage(
          status.status === "queued"
            ? "Your report is queued for analysis…"
            : "Reading your report. Scanned pages can take a little longer.",
        );
      }

      setResult(completedJob);
      if (completedJob.saved_to_history) {
        setSavedReportId(completedJob.report_id);
      }
      recordGuestAnalysis();
    } catch (requestError) {
      setError(
        requestError instanceof Error
          ? requestError.message
          : "An unexpected error occurred while analyzing the report.",
      );
    } finally {
      setIsSubmitting(false);
      setProcessingMessage("");
    }
  }

  return (
    <AppShell>
      <section className={`${styles.content} ${result ? styles.contentWide : ""}`}>
        <p className={styles.eyebrow}>
          <UploadIcon size={13} strokeWidth={2.6} aria-hidden="true" />
          WATER QUALITY CHECK
        </p>
        <h1>Analyze a water report</h1>
        <p className={styles.intro}>
          Upload a PDF or image of your water report. AquaCheck extracts the
          measurements with text recognition and compares them with reference
          ranges.
        </p>

        {!authLoading && !user && !guestLocked && trialStatusReady && (
          <p className={styles.saveNotice}>
            {GUEST_ANALYSIS_LIMIT - guestAnalysesUsed} free report analysis
            {GUEST_ANALYSIS_LIMIT - guestAnalysesUsed === 1 ? "" : "es"} remaining before sign-in.
          </p>
        )}

        {!guestLocked && (
          <form aria-busy={isSubmitting} className={styles.uploadForm} onSubmit={handleSubmit}>
            <label
              className={`${styles.fileLabel} ${isDragging ? styles.fileLabelDragging : ""}`}
              htmlFor="report-file"
              onDragEnter={(event) => { event.preventDefault(); setIsDragging(true); }}
              onDragOver={(event) => event.preventDefault()}
              onDragLeave={(event) => {
                if (!event.currentTarget.contains(event.relatedTarget)) setIsDragging(false);
              }}
              onDrop={(event) => {
                event.preventDefault();
                setIsDragging(false);
                selectFile(event.dataTransfer.files?.[0]);
              }}
            >
              <span className={styles.fileIcon} aria-hidden="true">
                <FileText size={22} strokeWidth={2.1} />
              </span>
              <span>
                <strong>{file ? file.name : "Choose or drop a report here"}</strong>
                <small>PDF, JPG, JPEG, or PNG · scanned reports use OCR</small>
              </span>
            </label>
            <input
              accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
              className={styles.fileInput}
              disabled={submissionDisabled}
              id="report-file"
              onChange={(event) => {
                selectFile(event.target.files?.[0]);
                event.target.value = "";
              }}
              type="file"
            />
            <button
              className={styles.submitButton}
              disabled={submissionDisabled}
              type="submit"
            >
              {isSubmitting ? "Analyzing report…" : "Analyze report"}
            </button>
          </form>
        )}

        {guestLocked && (
          <div className={styles.saveNotice} role="status">
            <strong>
              {guestAnalysesUsed >= GUEST_ANALYSIS_LIMIT
                ? "You’ve used your 2 free analyses."
                : "Sign in to continue."}
            </strong>
            <p>
              {trialStorageError ||
                "Create a free account or sign in to analyze more reports and save results to your history."}
            </p>
            <div className={styles.gateActions}>
              <Link href="/register" className={styles.btnActionInline}>Create free account</Link>
              <Link href="/login" className={styles.btnActionInline}>Sign in</Link>
            </div>
          </div>
        )}

        {isSubmitting && (
          <p className={styles.processing} role="status" aria-live="polite">
            <span className={styles.spinner} aria-hidden="true" />
            {processingMessage}
          </p>
        )}

        {error && (
          <p className={styles.error} role="alert">
            {error}
          </p>
        )}

        {!result && !manualAnalysis && canUseManualAnalysis && (
          <ManualParameterForm
            onAnalysis={setManualAnalysis}
            onComplete={recordGuestAnalysis}
          />
        )}

        {!result && manualAnalysis && <ReportInsights analysis={manualAnalysis} />}

        {result && (
          <AnalysisResult
            result={result}
            savedReportId={savedReportId}
            user={user}
            accessToken={accessToken}
            authLoading={authLoading}
            authError={authError}
          />
        )}
      </section>
    </AppShell>
  );
}

function AnalysisResult({
  result,
  savedReportId,
  user,
  accessToken,
  authLoading,
  authError,
}) {
  const analysis = result.analysis;
  const score =
    analysis.overall_score === null
      ? "Not enough data"
      : `${analysis.overall_score}/100`;

  return (
    <section aria-live="polite" className={styles.results}>
      <div className={styles.resultHeading}>
        <div>
          <p className={styles.eyebrow}>ANALYSIS COMPLETE</p>
          <h2>{result.filename}</h2>
          <p className={styles.muted}>
            {result.page_count} page{result.page_count === 1 ? "" : "s"} ·{" "}
            {analysis.parameters.length} measurement
            {analysis.parameters.length === 1 ? "" : "s"} found
          </p>
        </div>
        <div className={styles.score}>
          <span>Water score</span>
          <strong>{score}</strong>
        </div>
      </div>

      {savedReportId ? (
        <p className={styles.saveNotice} role="status">
          Saved to your account.{" "}
          <Link href={`/report/${savedReportId}`} className={styles.btnActionInline}>View saved report →</Link>
        </p>
      ) : authLoading ? (
        <p className={styles.saveNotice}>Checking whether this report can be saved…</p>
      ) : authError ? (
        <p className={styles.error} role="alert">
          Analysis completed, but your sign-in status could not be verified:
          {" "}{authError}. The report was not saved.
        </p>
      ) : !user || !accessToken ? (
        <p className={styles.saveNotice}>
          This analysis is not saved.{" "}
          <Link href="/login" className={styles.btnActionInline}>Sign in</Link> before your next upload to keep it
          in your report history.
        </p>
      ) : null}

      <ReportInsights analysis={analysis} />

      <p className={styles.disclaimer}>
        This screening is informational and is not a substitute for professional
        laboratory advice.
      </p>
    </section>
  );
}
