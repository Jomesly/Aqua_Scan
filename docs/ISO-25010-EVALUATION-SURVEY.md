# ISO/IEC 25010:2011 Software Quality Evaluation Survey Instrument

**Study Title:** TILAPIERS: A Hybrid YOLOv11 Web-Based Framework for Health Monitoring and Batch Identification of Nile Tilapia  
**Course / Section:** CS 401 – Thesis 2 · Section CS42S1  
**Institution:** College of Computer Studies, Technological Institute of the Philippines – Quezon City (in cooperation with BFAR)  
**Researchers:** John Lawrence S. Castillo, Nick Jamesly M. Figuracion, Ferdinand T. Masi Jr., Julian J. Urbano  
**Adviser:** Ms. Monaliza C. Gregorio · **Instructor:** Ms. Janice A. Capule  

---

## 1. Purpose & Instructions

This instrument evaluates the software product quality of the **Tilapiers** web application based on the **ISO/IEC 25010:2011** Systems and Software Quality Requirements and Evaluation (SQuaRE) standard (8 quality characteristics).

- **Part A — IT Experts** evaluate all **8 ISO/IEC 25010:2011 characteristics**: Functional Suitability, Performance Efficiency, Compatibility, Usability, Reliability, Security, Maintainability, and Portability.
- **Part B — End Users / Pond Operators** evaluate the **4 operator-facing characteristics**: Functional Suitability, Performance Efficiency, Usability, and Reliability, written in plain field language.

### 5-Point Likert Rating Scale

| Score | Verbal Interpretation | Description |
|:---:|---|---|
| **5** | Strongly Agree | The system consistently and completely demonstrates this quality attribute. |
| **4** | Agree | The system demonstrates this quality attribute with minor room for improvement. |
| **3** | Neutral / Moderately Agree | The system partially demonstrates this quality attribute. |
| **2** | Disagree | The system rarely demonstrates this quality attribute or has notable gaps. |
| **1** | Strongly Disagree | The system fails to demonstrate this quality attribute. |

---

## 2. Respondent Profile

- **Respondent ID:** `________________` (assigned by researcher for anonymity)
- **Date of Evaluation:** `________________`
- **Respondent Group:** `[ ] IT Expert` · `[ ] End User / Pond Operator`
- **Role / Affiliation:** `________________________________________`
- **Years of Experience (IT / Aquaculture):** `[ ] < 1 yr` · `[ ] 1–3 yrs` · `[ ] 4–6 yrs` · `[ ] 7+ yrs`
- **Device Used During Evaluation:** `[ ] Desktop / Laptop Browser` · `[ ] Mobile Phone Browser` · `[ ] Both`

---

## 3. Part A — IT Expert Evaluation Form (All 8 ISO/IEC 25010:2011 Characteristics)

Please check (`✓`) the column that best reflects your assessment of Tilapiers after testing login, pond setup, Smart Auto-Detect Capture (single-fish Side A/B screening & group-photo counting), hand-count comparison, history/reports, settings, and backup/restore.

### A1. Functional Suitability (Completeness, Correctness, Appropriateness)
| # | Statement | 5 | 4 | 3 | 2 | 1 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| FS1 | Smart Capture accurately distinguishes single-fish photos (prompting for Side B) from multi-fish group photos and offers a working manual override. | [ ] | [ ] | [ ] | [ ] | [ ] |
| FS2 | Single-fish screening detects and labels visible skin defects (Healthy, Skin erosion, Red sores) with confidence scores and merges Side A & Side B correctly. | [ ] | [ ] | [ ] | [ ] | [ ] |
| FS3 | Group-photo counting outlines, numbers (`#1..#N`), counts, and screens each fish, and accurately compares system counts against operator hand counts (MAE, RMSE, bias). | [ ] | [ ] | [ ] | [ ] | [ ] |
| FS4 | Pond health, condition factor K, harvest readiness, round history, and CSV exports produce complete and consistent outputs for aquaculture monitoring. | [ ] | [ ] | [ ] | [ ] | [ ] |

### A2. Performance Efficiency (Time Behavior, Resource Utilization, Capacity)
| # | Statement | 5 | 4 | 3 | 2 | 1 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| PE1 | Single-fish screening and Smart Capture routing complete promptly without freezing or blocking concurrent browser requests. | [ ] | [ ] | [ ] | [ ] | [ ] |
| PE2 | Group-photo segmentation and per-fish screening run within acceptable turnaround time on standard CPU hardware and report inference duration transparently. | [ ] | [ ] | [ ] | [ ] | [ ] |
| PE3 | High-resolution phone uploads are safely bounded in memory (input downscaling, 20 MB upload cap, decompression-bomb guard) without crashing the server. | [ ] | [ ] | [ ] | [ ] | [ ] |
| PE4 | Dashboard, History pagination, and Evaluation pages load responsively across desktop and mobile viewports. | [ ] | [ ] | [ ] | [ ] | [ ] |

### A3. Compatibility (Co-existence, Interoperability)
| # | Statement | 5 | 4 | 3 | 2 | 1 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| CO1 | The web application runs cleanly across modern desktop and mobile browsers (Chrome, Edge, Safari, Firefox) without proprietary plugins. | [ ] | [ ] | [ ] | [ ] | [ ] |
| CO2 | Exported Fish and Rounds CSV files open cleanly in standard spreadsheet tools (Excel, Google Sheets, LibreOffice Calc) with preserved headers and formula-injection escaping. | [ ] | [ ] | [ ] | [ ] | [ ] |
| CO3 | Standard phone camera photos (JPEG/PNG with EXIF orientation) upload and render upright without manual pre-conversion. | [ ] | [ ] | [ ] | [ ] | [ ] |
| CO4 | Backup `.zip` archives and SQLite database upgrades remain compatible with earlier single-fish and batch rounds. | [ ] | [ ] | [ ] | [ ] | [ ] |

### A4. Usability (Appropriateness Recognizability, Learnability, Operability, User Error Protection, Aesthetics, Accessibility)
| # | Statement | 5 | 4 | 3 | 2 | 1 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| US1 | Navigation (Home, Scan, Ponds, History, Settings) and page layouts are clear, uncluttered, and easy to learn without a manual. | [ ] | [ ] | [ ] | [ ] | [ ] |
| US2 | Forms protect against user errors with clear validation messages, confirmation dialogs before destructive actions, and photo quality tips when no fish is detected. | [ ] | [ ] | [ ] | [ ] | [ ] |
| US3 | Interactive controls support keyboard navigation, Show/Hide password toggles, screen-reader announcements (`aria-live`), and accessible touch targets (`>= 44 px`). | [ ] | [ ] | [ ] | [ ] | [ ] |
| US4 | Both light and dark themes maintain clear visual hierarchy and readable contrast on desktop (1280×800) and mobile (390×844) screens. | [ ] | [ ] | [ ] | [ ] | [ ] |

### A5. Reliability (Maturity, Availability, Fault Tolerance, Recoverability)
| # | Statement | 5 | 4 | 3 | 2 | 1 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| RE1 | Invalid, empty, corrupted, or oversized files are rejected cleanly (HTTP 400 / 413) without crashing the backend or corrupting active rounds. | [ ] | [ ] | [ ] | [ ] | [ ] |
| RE2 | Concurrent operations (capturing while completing, deleting, or restoring a backup) preserve database and photo integrity without orphan files or race corruption. | [ ] | [ ] | [ ] | [ ] | [ ] |
| RE3 | Full backup and restore recovers ponds, rounds, fish, hand counts, cutoffs, and photos atomically, leaving live data untouched if a damaged backup is uploaded. | [ ] | [ ] | [ ] | [ ] | [ ] |
| RE4 | Missing or unavailable model weights degrade gracefully (reporting "Not screened" / model status instead of crashing or fabricating predictions). | [ ] | [ ] | [ ] | [ ] | [ ] |

### A6. Security (Confidentiality, Integrity, Non-repudiation, Accountability, Authenticity)
| # | Statement | 5 | 4 | 3 | 2 | 1 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| SE1 | Passwords are stored with strong salted hashing (PBKDF2-SHA256) and login endpoints resist enumeration and brute-force attempts. | [ ] | [ ] | [ ] | [ ] | [ ] |
| SE2 | Authenticated routes enforce signed `HttpOnly` / `SameSite=Lax` session cookies with server-side `session_epoch` revocation on logout, password change, and backup restore. | [ ] | [ ] | [ ] | [ ] | [ ] |
| SE3 | File uploads, reroute paths, photo serving, and archive extraction prevent path traversal, zip-slip, and arbitrary file deletion outside the round folder. | [ ] | [ ] | [ ] | [ ] | [ ] |
| SE4 | Database queries use parameterized statements, editable help content renders safely without raw HTML injection, and CSV exports mitigate formula injection. | [ ] | [ ] | [ ] | [ ] | [ ] |

### A7. Maintainability (Modularity, Reusability, Analyzability, Modifiability, Testability)
| # | Statement | 5 | 4 | 3 | 2 | 1 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| MA1 | Vision post-processing (`counting.py`), aquaculture rules (`rules/`), persistence (`db.py`), and HTTP routing (`api.py`) are cleanly modularized. | [ ] | [ ] | [ ] | [ ] | [ ] |
| MA2 | Screening and counting cutoffs (`det_conf`, `referral_conf`, `batch_seg_conf`, readiness limits) are configurable via Settings with dated change history. | [ ] | [ ] | [ ] | [ ] | [ ] |
| MA3 | Automated test suites (pytest, frontend unit tests, ESLint/typecheck, Playwright E2E + axe accessibility) and `eval_unseen.py` make regressions easy to detect. | [ ] | [ ] | [ ] | [ ] | [ ] |
| MA4 | Model weights (`TILAPIERS_YOLO_WEIGHTS`, `TILAPIERS_SEG_WEIGHTS`) can be swapped through environment configuration without rewriting application code. | [ ] | [ ] | [ ] | [ ] | [ ] |

### A8. Portability (Adaptability, Installability, Replaceability)
| # | Statement | 5 | 4 | 3 | 2 | 1 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| PO1 | The web app adapts seamlessly between desktop workstations and mobile phones over a local Wi-Fi network with no app-store installation required. | [ ] | [ ] | [ ] | [ ] | [ ] |
| PO2 | Fresh setup from source uses standard Python (`requirements.txt`), Node (`package.json`), and bundled weights with straightforward launch scripts. | [ ] | [ ] | [ ] | [ ] | [ ] |
| PO3 | All application state is self-contained in SQLite + `uploads/`, making migration between machines straightforward via Backup & Restore. | [ ] | [ ] | [ ] | [ ] | [ ] |
| PO4 | Both YOLO models can be replaced by newer Ultralytics weights trained with matching class definitions without changing database schemas or UI screens. | [ ] | [ ] | [ ] | [ ] | [ ] |

---

## 4. Part B — End User / Pond Operator Evaluation Form (Plain Language)

Please rate your agreement (`5 = Strongly Agree` to `1 = Strongly Disagree`) based on trying Tilapiers during pond sampling.

### B1. Functional Suitability (Does it do what pond sampling needs?)
| # | Statement | 5 | 4 | 3 | 2 | 1 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| U-FS1 | I can just take or choose a photo and the app automatically knows whether I photographed one fish or a group of fish. | [ ] | [ ] | [ ] | [ ] | [ ] |
| U-FS2 | When one fish is detected, the app clearly prompts me to photograph the other side (Side B) and shows whether the fish is Normal, Watch, or Needs action. | [ ] | [ ] | [ ] | [ ] | [ ] |
| U-FS3 | When I photograph a group of fish, the app clearly outlines and numbers each fish, gives the total count, and lets me compare it with my own hand count. | [ ] | [ ] | [ ] | [ ] | [ ] |
| U-FS4 | Home, Ponds, History, and CSV reports give me the pond health, weight, and past round records I need for daily decisions. | [ ] | [ ] | [ ] | [ ] | [ ] |

### B2. Performance Efficiency (Is it fast enough at the pond?)
| # | Statement | 5 | 4 | 3 | 2 | 1 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| U-PE1 | Uploading a single-fish photo returns the defect check quickly enough to photograph both sides before releasing the fish. | [ ] | [ ] | [ ] | [ ] | [ ] |
| U-PE2 | Uploading a group photo counts and outlines the fish in a reasonable time while showing clear loading feedback. | [ ] | [ ] | [ ] | [ ] | [ ] |
| U-PE3 | Switching between Home, Ponds, History, and Settings feels smooth on my phone or computer. | [ ] | [ ] | [ ] | [ ] | [ ] |

### B3. Usability (Is it easy and comfortable to use?)
| # | Statement | 5 | 4 | 3 | 2 | 1 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| U-US1 | Logging in, viewing or hiding my password, and signing out are straightforward. | [ ] | [ ] | [ ] | [ ] | [ ] |
| U-US2 | Buttons, photo tiles, and text are easy to tap and read outdoors on a mobile screen in light or dark mode. | [ ] | [ ] | [ ] | [ ] | [ ] |
| U-US3 | When a photo is blurry, dark, or has no visible fish, the app tells me clearly what to fix and lets me retake right away. | [ ] | [ ] | [ ] | [ ] | [ ] |
| U-US4 | If the app ever misclassifies a single fish as a group photo (or vice versa), it is easy to switch modes with one tap. | [ ] | [ ] | [ ] | [ ] | [ ] |

### B4. Reliability (Can I trust it during a round?)
| # | Statement | 5 | 4 | 3 | 2 | 1 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| U-RE1 | If I pause a sampling round, I can easily find and continue my draft round from the Home screen without losing earlier photos. | [ ] | [ ] | [ ] | [ ] | [ ] |
| U-RE2 | Hand counts I enter on a group photo stay saved even after completing the round and reloading the page. | [ ] | [ ] | [ ] | [ ] | [ ] |
| U-RE3 | The app warns me clearly before deleting a fish, a group photo, or a draft round, and lets me back up all my records. | [ ] | [ ] | [ ] | [ ] | [ ] |

---

## 5. Open-Ended Feedback

1. What feature worked best during your evaluation?  
   `__________________________________________________________________________`
2. What part was confusing, slow, or needs improvement before field deployment?  
   `__________________________________________________________________________`
3. Additional comments or suggestions:  
   `__________________________________________________________________________`

---

## 6. Scoring Guide & Interpretation

### Computation Formulas
1. **Item Weighted Mean ($\bar{x}_i$):**
   $$\bar{x}_i = \frac{5 f_5 + 4 f_4 + 3 f_3 + 2 f_2 + 1 f_1}{N}$$
   where $f_k$ is the number of respondents choosing score $k$ and $N$ is the total number of respondents in that group.
2. **Characteristic Mean ($\bar{X}_c$):** arithmetic mean of all item weighted means within characteristic $c$.
3. **Overall Weighted Mean ($\bar{X}_{\text{overall}}$):** arithmetic mean of all characteristic means for each respondent group (IT Experts vs. End Users / Pond Operators), reported separately and combined.

### Interpretation Scale (5-Point Likert Bands)

| Weighted Mean Range | Verbal Interpretation | Quality Rating |
|---|---|---|
| **4.21 – 5.00** | Strongly Agree | Excellent |
| **3.41 – 4.20** | Agree | Very Good |
| **2.61 – 3.40** | Neutral / Moderately Agree | Good / Acceptable |
| **1.81 – 2.60** | Disagree | Fair / Needs Improvement |
| **1.00 – 1.80** | Strongly Disagree | Poor |

---

## 7. Sample Summary Tally Table (Blank — Fill After Field Evaluation)

> **Note:** Leave blank until actual survey responses are collected from IT Experts and End Users / Pond Operators. Do not enter placeholder or fabricated scores.

### IT Experts Summary ($N =$ `___`)
| ISO/IEC 25010 Characteristic | Mean Score | Verbal Interpretation | Quality Rating |
|---|:---:|---|---|
| Functional Suitability | | | |
| Performance Efficiency | | | |
| Compatibility | | | |
| Usability | | | |
| Reliability | | | |
| Security | | | |
| Maintainability | | | |
| Portability | | | |
| **Overall IT Expert Mean** | | | |

### End Users / Pond Operators Summary ($N =$ `___`)
| ISO/IEC 25010 Characteristic | Mean Score | Verbal Interpretation | Quality Rating |
|---|:---:|---|---|
| Functional Suitability | | | |
| Performance Efficiency | | | |
| Usability | | | |
| Reliability | | | |
| **Overall End User Mean** | | | |
