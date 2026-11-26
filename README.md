# 💧 AquaCheck – Smart Water Quality Analyzer

AquaCheck is a web-based platform that helps users understand water quality reports by extracting measurements, comparing them against configured reference standards, and presenting the results through visualizations and simple explanations.

Instead of manually interpreting technical laboratory reports, users can upload a PDF or image and receive a structured analysis of the recognized water quality parameters.

> **Note:** AquaCheck provides an informational screening of the measurements recognized in a report. It is not a certified laboratory test or a guarantee that water is safe to drink.

---

## 🎯 Problem Statement

Water quality reports contain technical parameters, numerical values, measurement units, and reference limits.

For ordinary users, understanding these results can be difficult.

For example:

```text
Parameter     Value       Reference Range
------------------------------------------
pH            7.8         6.5 – 8.5
TDS           650 mg/L    500 mg/L
Iron          0.5 mg/L    0.3 mg/L
```

Users may struggle to understand:
- What each parameter represents.
- Whether a measurement is within its reference range.
- Which measurements need attention.
- What the overall analysis indicates.
- How their results compare with previous reports.

AquaCheck aims to make these reports easier to interpret.

---

## 💡 Solution

AquaCheck converts uploaded water quality reports into structured measurements and understandable analysis.

### How it works

```text
        Water Quality Report
                 |
                 ▼
          Upload PDF / Image
                 |
                 ▼
          Document Processing
                 |
                 ▼
       Text Extraction / OCR
                 |
                 ▼
        Parameter Extraction
                 |
                 ▼
        Data Validation
                 |
                 ▼
       Reference Range Analysis
                 |
                 ▼
          Score Calculation
                 |
                 ▼
       Recommendations & Explanation
                 |
                 ▼
       Visual Report & History
```

---

## ✨ Key Features

### 1. Report Upload
- Upload water quality reports in PDF, JPG, JPEG, and PNG formats.
- Validate uploaded file types and contents.
- Apply file-size, page-count, and image-dimension limits.

### 2. Text Extraction and OCR
- Extract embedded text from digital PDFs using PyMuPDF.
- Use Tesseract OCR for scanned PDF pages and uploaded images.
- Extract readable water quality measurements from supported reports.

### 3. Parameter Identification
Recognizes supported water quality parameters, including:

- pH
- TDS
- Turbidity
- Total Hardness
- Chloride
- Fluoride
- Nitrate
- Iron

Extracted measurements are converted into structured data for further processing.

### 4. Rule-Based Water Quality Analysis

The analysis engine compares recognized values against the reference ranges configured in the application.

Each parameter receives one of the following classifications:

| Status | Meaning |
|---|---|
| Within Range | Measurement is within the configured reference range. |
| Attention | Measurement is outside the preferred range but within the configured permissible range. |
| Outside Range | Measurement is outside the configured permissible limits. |
| Unavailable | A value or applicable reference range is unavailable. |

### 5. Overall Score Calculation

AquaCheck calculates an overall score using the available parameter classifications.

| Classification | Score |
|---|---:|
| Within Range | 100 |
| Attention | 50 |
| Outside Range | 0 |

The overall score is the mean of the available parameter scores. At least three scoreable parameters are required to calculate it.

This score is an application-defined screening indicator, not an official drinking-water safety rating.

### 6. Understandable Explanations
- Generate plain-language explanations from the analysis results.
- Provide explanations in supported languages, including English and Tamil in the frontend.
- Display recommendations based on recognized measurements.
- Use deterministic, rule-based formatting rather than requiring a hosted LLM or downloaded language model.

### 7. Interactive Visualizations
- Display water quality results through visual report components.
- Use Three.js to render an interactive 3D water-glass visualization.
- Represent recognized parameters through visual particles.
- Explore parameter details and their classifications.

The 3D visualization is illustrative and does not represent the actual physical appearance or composition of the water sample.

### 8. Authentication and Report History
- Supabase Authentication for user registration and login.
- MongoDB Atlas for storing report metadata, extracted measurements, and analysis results.
- User-specific report history.
- View previous reports and their analysis.
- Delete saved reports.

Uploaded report files are processed for analysis; their original file contents are not stored in MongoDB Atlas.

### 9. Background Report Processing
- Redis-backed job queue using RQ.
- Process report extraction and analysis through separate worker processes.
- Track job states such as queued, processing, completed, and failed.
- Support multiple workers for increased processing concurrency.

---

## 🛠️ Technology Stack

| Technology | Purpose |
|---|---|
| Next.js | Frontend application |
| React | User interface |
| CSS Modules / CSS | Styling and responsive layouts |
| Python | Backend processing |
| FastAPI | REST API development |
| MongoDB Atlas | Report data and history |
| Supabase Auth | User authentication |
| PyMuPDF | PDF text extraction |
| Tesseract OCR | Scanned document and image text recognition |
| Pillow | Image processing |
| Pandas | Score calculation and data processing |
| Pydantic | Data validation and schemas |
| Redis | Background job storage and queue |
| RQ | Background report-processing workers |
| Three.js | Interactive 3D visualization |
| Lucide React | Interface icons |
| Git & GitHub | Version control |

---

## 🏗️ System Architecture

```text
                 USER
                   |
                   ▼
          NEXT.JS FRONTEND
                   |
                   ▼
            FASTAPI BACKEND
                   |
       ┌───────────┼────────────┐
       |           |            |
       ▼           ▼            ▼
  PDF Processing  Image OCR   Authentication
  (PyMuPDF)       (Tesseract)  (Supabase)
       |           |            |
       └───────────┼────────────┘
                   |
                   ▼
          PARAMETER EXTRACTION
                   |
                   ▼
           DATA VALIDATION
                   |
                   ▼
          ANALYSIS ENGINE
                   |
        ┌──────────┴───────────┐
        |                      |
        ▼                      ▼
  Reference Rules       Score Calculation
        |                      |
        └──────────┬───────────┘
                   |
                   ▼
         EXPLANATION ENGINE
                   |
                   ▼
          RESULTS & REPORTS
                   |
        ┌──────────┴───────────┐
        |                      |
        ▼                      ▼
    MongoDB Atlas         Frontend
   Report History       Visualizations
```

Redis and RQ handle background report-analysis jobs separately from the API process.

---

## 🔐 Security and Data Handling

- Supabase is used for authentication.
- The backend verifies Supabase access tokens.
- MongoDB credentials remain on the backend.
- Saved reports are associated with the verified user ID.
- Report history queries are restricted to the authenticated user.
- Uploaded files are validated before processing.
- File size, page count, image dimensions, and OCR execution time are limited.


## ⚠️ Disclaimer

AquaCheck is intended to help users understand the measurements presented in water quality reports.

Its results depend on the information successfully extracted and the reference standards configured in the application. It does not test for every possible contaminant and must not replace professional laboratory testing or qualified water-safety advice.

---