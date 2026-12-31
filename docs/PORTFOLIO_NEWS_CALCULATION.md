# Portfolio News Agent — Calculation & Scoring Methodology

This document describes the deterministic, zero-cost calculation pipeline used by the Portfolio News Agent. The numbers below are taken from `portfolio_news/services/` (`rule_based_analyzer.py`, `holding_matcher.py`, `alert_scoring.py`, `deduplication.py`, `unusual_activity.py`, `pipeline.py`), `filing_intelligence/services/classifier.py` and the `news` section of `backend/config/pwms_config.json`.

The Portfolio News pipeline does not require a hosted AI/LLM API. News classification, portfolio matching, impact scoring, alert scoring, corporate-filing classification, deduplication, notification tiering, and unusual-activity detection are deterministic.

---

## 1. End-to-End Calculation Flow

The system processes an article or filing through these stages:

1. Build portfolio-aware news queries.
2. Retrieve candidate news/articles.
3. Match the article to portfolio holdings.
4. Calculate holding match strength.
5. Calculate article relevance.
6. Determine sentiment.
7. Determine news category.
8. Calculate article impact score.
9. Convert impact score into an impact level.
10. Determine materiality.
11. Calculate source confidence.
12. Determine time horizon.
13. Calculate portfolio alert score.
14. Apply recency and source-quality weighting.
15. Apply minimum alert/relevance thresholds.
16. Determine notification tier.
17. Deduplicate/cluster related events.
18. Aggregate multiple sources for the same event.
19. Detect unusual activity where sufficient historical data exists.
20. For corporate filings, additionally classify the filing and convert filing severity into the shared scoring model.

The important distinction is:

- **Impact score** answers: “How important is this event in general?”
- **Portfolio alert score** answers: “How important is this event for this specific portfolio holding?”
- **Notification tier** answers: “Should this be surfaced immediately?”
- **Unusual activity** answers: “Is this amount of news activity unusually high compared with the baseline?”

---

# 2. Query Generation

Query generation does not itself produce a numerical score.

For each portfolio holding, the query builder can use:

- Primary company/security name.
- Event-specific terms such as:
  - earnings
  - regulatory
  - acquisition
  - management
  - litigation
  - order
- Security symbol where available.
- Sector-level queries.
- Macro queries.

The generated query set is capped to avoid excessive requests. The caps come from the `news` section of `pwms_config.json`:

| Setting | Default |
|---|---:|
| `max_queries_per_holding` | 15 |
| `max_underlying_queries_per_holding` | 5 |
| `max_macro_queries_per_holding` | 2 |
| `min_symbol_length_for_standalone_query` | 3 |

Event suffixes (`event_query_suffixes`) are earnings, regulatory, acquisition, management, litigation and order. Sector queries use the template `Indian {sector} sector`, and macro topics come from `macro_topics_by_sector`.

These queries are used to retrieve candidate articles from the configured news source, currently including Google News RSS for the general-news path.

---

# 3. Holding Match Score

The holding matcher calculates how strongly an article is connected to a particular portfolio holding.

The match score is based on where and how the identifier appears.

## 3.1 Direct Identifier Matches

| Match condition | Score |
|---|---:|
| Direct company/security identifier in title | 100 |
| Direct company/security identifier in body | 70 |
| Symbol in title | 95 |
| Symbol in body | 65 |
| ISIN in title | 100 |
| ISIN in body | 80 |
| Underlying name in title | 85 |
| Underlying name in body | 60 |
| Underlying ISIN in title | 90 |
| Underlying ISIN in body | 75 |
| Sector/macro relationship (only when `news.allow_sector_context` is `true`) | 50 |

A title match is generally stronger because the title is a concentrated representation of the article's subject.

## 3.2 Relevance Threshold

An article is considered relevant to a holding when:

```text
holding_match_score >= 50
```

Therefore:

- 100 = very strong direct match.
- 90–99 = very strong identifier match.
- 70–89 = strong direct/underlying match.
- 50–69 = acceptable contextual/sector relationship.
- Below 50 = not considered relevant to the holding.

The matcher also exposes match strength so the pipeline can prefer stronger holding matches when several portfolio candidates are possible.

---

# 4. Article Relevance Score

The deterministic rule-based analyzer calculates an article-level relevance score. It depends on whether the headline/snippet names the holding.

**The text names the holding** (a direct identifier or a disclosed underlying):

1. Start at **60**.
2. Add **15** for each matched holding term, up to two matched terms.
3. Add **10** when the article came from a query that is not broad.
4. Cap the result at **100**.

```text
relevance_score =
    60
    + 15 × min(number_of_matched_holding_terms, 2)
    + 10 if query_is_not_broad
relevance_score = min(relevance_score, 100)
```

**The text does not name the holding:**

| Case | Relevance score |
|---|---:|
| Broad (sector/macro) query and `news.allow_sector_context` is `true` | 50 |
| Broad (sector/macro) query, sector context disabled (default) | 35 |
| Any other query | 40 |

A query counts as broad when it contains "sector", "rbi", "interest rates", "usd/inr", "crude oil", "inflation" or "tariffs".

The analyzer marks an article relevant only when `relevance_score >= 50` **and** `impact_score >= 20`. This score is separate from the holding match score.

### Example

If an article:

- matches two holding terms, and
- came from a specific company/event query,

then:

```text
60 + 15 + 15 + 10 = 100
```

---

# 5. Sentiment Calculation

Sentiment is deterministic and keyword based.

The analyzer counts configured positive and negative signals.

Possible outputs are Positive, Negative, Mixed and Neutral:

| Positive signals | Negative signals | Sentiment |
|---|---|---|
| at least one | at least one | Mixed |
| at least one | none | Positive |
| none | at least one | Negative |
| none | none | Neutral |

Matches are whole-word and honour negation (see "Relevance gating and explanations" below).

This is not an LLM sentiment model. It is intentionally deterministic so that the Portfolio News system can operate without an AI API key.

Sentiment is an input to interpretation and does not by itself determine the portfolio alert score.

---

# 6. News Category Calculation

The analyzer maps articles into deterministic categories using keyword/rule groups.

The categories (`NewsCategory`) are:

Earnings, Regulatory, Legal, Management, M&A, Product, Contract, Order, Corporate Governance, Promoter, Capital Allocation, Analyst, Industry, Macro and Other.

The category with the most keyword hits wins; with no hits the category is Other.

Category selection is separate from the numerical impact score.

---

# 7. Impact Score

The impact score estimates how materially important the article is independent of the exact portfolio allocation.

The current deterministic model uses:

- Base score: **20**
- Critical signals: **+38 each**, maximum 2 counted
- High-impact signals: **+22 each**, maximum 3 counted
- Medium-impact signals: **+8 each**, maximum 4 counted
- Source-tier contribution: **+8** for tier 1, **+4** for tier 2, **+0** otherwise
- Final score capped at **100**

Conceptually:

```text
impact_score =
    20
    + critical_signal_points
    + high_signal_points
    + medium_signal_points
    + source_quality_points
```

With the signal-count limits:

```text
critical contribution <= 2 × 38
high contribution     <= 3 × 22
medium contribution   <= 4 × 8
```

Finally:

```text
impact_score = min(impact_score, 100)
```

## 7.1 Avoiding Double Counting

The analyzer contains logic to avoid unnecessarily double-counting generic medium-impact signals when a more specific high-impact signal has already captured the same event.

For example, a highly specific severe event should not receive an additional unrelated generic increment merely because the same wording also happens to match a broad medium-impact keyword.

---

# 8. Impact Level

The numerical impact score is converted into a categorical impact level.

| Impact score | Impact level |
|---:|---|
| 81–100 | CRITICAL |
| 61–80 | HIGH |
| 41–60 | MODERATE |
| 21–40 | LOW |
| 0–20 | VERY LOW |

This mapping is deterministic. The thresholds come from `news.impact_thresholds` in `pwms_config.json` (`critical` 81, `high` 61, `moderate` 41, `low` 21).

### Example

An impact score of:

- 95 → CRITICAL
- 72 → HIGH
- 50 → MODERATE
- 30 → LOW
- 15 → VERY LOW

---

# 9. Materiality

Materiality uses the same numerical bands as impact level.

| Score | Materiality |
|---:|---|
| 81–100 | CRITICAL |
| 61–80 | HIGH |
| 41–60 | MODERATE |
| 21–40 | LOW |
| 0–20 | TRIVIAL |

Materiality answers a slightly different question from sentiment:

> How materially important is this event to the security/business?

A negative article is not automatically highly material, and a positive article is not automatically highly material.

---

# 10. Confidence Calculation

Confidence represents how much trust the deterministic analyzer has in its interpretation.

The current model starts at:

```text
confidence = 0.78
```

Penalties can apply when important evidence is missing.

Current deductions include:

| Condition | Adjustment |
|---|---:|
| Missing article description | -0.12 |
| Missing source, or source reported as "Google News" | -0.08 |
| Broad query and the text does not name the holding | -0.08 |

The final confidence is bounded:

```text
confidence >= 0.35
confidence <= 0.95
```

Therefore:

```text
confidence = clamp(calculated_confidence, 0.35, 0.95)
```

Confidence is later used directly in portfolio alert scoring.

---

# 11. Time Horizon

The analyzer assigns a deterministic time horizon based on the event type/signals.

The values are Short term, Medium term, Long term and Unspecified. They are checked in this order:

1. Short-horizon keywords in the text → **Short term**.
2. Category Earnings, Regulatory, Legal, M&A or Management → **Medium term**.
3. Long-horizon keywords → **Long term**.
4. Otherwise → **Unspecified**.

Time horizon is descriptive and does not replace the numerical alert score.

---

# 12. Portfolio Alert Score

This is the most important portfolio-specific calculation.

The alert score combines:

1. Article impact.
2. Portfolio exposure/holding weight.
3. Analyzer confidence.
4. Source quality.
5. Recency.

The formula is:

```text
alert_score =
    impact_score
    × (portfolio_weight_percent / 100)
    × confidence
    × source_quality_weight
    × recency_weight
```

The final value is clamped to:

```text
0 <= alert_score <= 100
```

and rounded to two decimal places.

## 12.1 Why Portfolio Weight Matters

A major event affecting a company is not equally important to every portfolio.

For example:

- Holding A has 2% portfolio weight.
- Holding B has 25% portfolio weight.

If the same event has the same impact and confidence, Holding B should normally produce a materially larger portfolio alert score.

The portfolio weight therefore converts generic news importance into portfolio-specific importance.

---

# 13. Source Quality Weight

The alert score applies a source-quality multiplier.

The weights come from `news.source_quality_weights`:

| Source tier | Weight |
|---|---:|
| Tier 1 (`news.tier_1_publishers`, for example Reuters, Bloomberg, Moneycontrol, NSE, BSE, SEBI, RBI) | 1.0 |
| Tier 2 (`news.tier_2_publishers`, for example The Hindu BusinessLine, Business Today, Financial Express) | 0.75 |
| Tier 3 (everything else) | 0.5 |

When no source quality is supplied, the multiplier is a neutral 1.0.

This prevents a low-quality or weakly attributed article from automatically receiving the same portfolio importance as a high-quality source.

The source-quality system is intentionally deterministic and does not require an external AI service.

---

# 14. Recency Weight

News becomes less urgent as it ages.

The current recency calculation (`news.recency`: `fresh_days` 1, `floor_days` 7, `floor_weight` 0.5) is:

### Article <= 1 day old

```text
recency_weight = 1.0
```

### Article between 1 and 7 days old

The weight decreases linearly from 1.0 to 0.5:

```text
recency_weight =
    1.0 - ((age_days - 1) / 6) × 0.5
```

### Article >= 7 days old

```text
recency_weight = 0.5
```

### Missing publication timestamp

```text
recency_weight = 1.0
```

This prevents older articles from being treated as equally urgent as new developments while still allowing older material to remain useful.

---

# 15. Complete Alert Score Example

Assume:

- Impact score = 80
- Portfolio weight = 12%
- Confidence = 0.90
- Source quality weight = 1.00
- Recency weight = 0.90

Then:

```text
alert_score =
    80
    × 0.12
    × 0.90
    × 1.00
    × 0.90

= 7.776
```

Rounded:

```text
alert_score = 7.78
```

The important point is that an article can have a high generic impact score while still producing a relatively modest portfolio alert if the affected holding represents a small portion of the portfolio.

---

# 16. Minimum Relevance Threshold

The Portfolio News monitor uses:

```text
NEWS_MONITOR_MIN_RELEVANCE_SCORE = 30
```

An analysis whose relevance score is below this value is marked non-relevant before the alert is created. The analyzer's own rule (relevance ≥ 50 and impact ≥ 20, section 4) is stricter, so with the defaults this environment variable only matters if you raise it above 50.

---

# 17. Minimum Alert Score

The default minimum alert score is:

```text
NEWS_MONITOR_MIN_ALERT_SCORE = 2.0
```

An alert with a score below this threshold is kept in the database (for idempotency and audit) but marked non-relevant, so it is hidden from the user-facing feed and cannot trigger a push.

This prevents very small portfolio exposures combined with weak/old/low-confidence news from flooding the Portfolio News feed.

---

# 18. Notification Tier

The notification tier is derived from the impact level:

| Impact level | Notification tier | Behaviour |
|---|---|---|
| CRITICAL | Critical | Immediate Web Push |
| HIGH | High | Immediate Web Push |
| MODERATE | Moderate | Daily digest, no immediate push |
| LOW, VERY LOW | Low | Stored in the feed/history, no notification |

Immediate Web Push is sent only for relevant **HIGH** and **CRITICAL** alerts that have not been delivered yet, subject to the retry window below. The alert score is a ranking signal; it does not remove a relevant Moderate alert from the digest.

This separation is intentional:

> Not every article that is stored should generate a push notification.

The Portfolio News page can contain more information than the immediate notification channel.

---

# 19. Notification Cooldown

Each alert is pushed at most once (`notification_sent`). The setting

```text
NEWS_NOTIFICATION_COOLDOWN = 86400 seconds
```

(24 hours) is the window in which an alert whose push has not been delivered yet is retried on later runs. An alert older than this is no longer pushed; it stays in the feed. The same window applies to filing alerts. Duplicate pushes for one event are avoided by event clustering (section 20), which attaches new sources to the existing alert instead of creating a new one.

---

# 20. Event Deduplication and Clustering

Deduplication is not a financial score. It determines whether multiple articles represent the same event.

The system uses several levels of matching:

1. Exact URL match.
2. Exact article fingerprint.
3. Fuzzy title similarity.
4. Conservative event-family/entity-token matching.

The fuzzy title threshold is approximately:

```text
0.72
```

The event-cluster window is configurable and currently defaults to:

```text
NEWS_EVENT_CLUSTER_WINDOW = 3
```

that is, candidates published within 3 days either side of the article are compared. Fuzzy and event-family matches also need at least two meaningful shared headline tokens.

The purpose is to avoid showing:

- Reuters report
- Exchange filing
- Economic Times report
- Company announcement

as four completely unrelated alerts when they all describe the same event.

---

# 21. Cross-Source Aggregation

When multiple sources describe the same event, the system can aggregate the sources into the same event cluster.

This provides two benefits:

1. Reduced duplicate alerts.
2. Increased confidence through independent source coverage.

Corporate filings can therefore upgrade or enrich an existing news event instead of necessarily creating a second unrelated alert.

---

# 22. Holding Match Priority

When an article can potentially match several holdings, the pipeline sorts candidates by match strength.

The strongest identifiers are preferred:

1. ISIN/direct security identifier.
2. Company/security name.
3. Symbol.
4. Underlying identifiers.
5. Body-only evidence.
6. Sector/macro relationship.

This reduces accidental association of a company-specific article with an unrelated holding merely because both belong to the same sector.

---

# 23. Corporate Filing Intelligence

Corporate filings use a separate deterministic classifier before entering the shared Portfolio News scoring pipeline.

The classifier assigns a base event score according to the filing type.

## 23.1 Filing Base Scores

| Filing event | Base score |
|---|---:|
| FRAUD | 92 |
| FRAUD_ALLEGATION | 72 |
| INSOLVENCY | 92 |
| BANKRUPTCY | 95 |
| DEFAULT | 90 |
| REGULATORY_ACTION | 68 |
| RATING_DOWNGRADE | 68 |
| REGULATORY_BAN | 90 |
| MAJOR_REGULATORY_ACTION | 82 |
| AUDITOR_QUALIFICATION | 84 |
| CEO_RESIGNATION | 70 |
| CFO_RESIGNATION | 70 |
| DIRECTOR_RESIGNATION | 65 |
| AUDITOR_RESIGNATION | 68 |
| MAJOR_INVESTIGATION | 68 |
| MAJOR_ACQUISITION | 66 |
| ACQUISITION | 50 |
| MERGER | 58 |
| DEMERGER | 58 |
| MAJOR_FUND_RAISING | 66 |
| FUND_RAISING | 48 |
| PREFERENTIAL_ISSUE | 50 |
| BUYBACK | 48 |
| BONUS | 45 |
| STOCK_SPLIT | 45 |
| DIVIDEND | 45 |
| SIGNIFICANT_PROMOTER_PLEDGE | 66 |
| PROMOTER_PLEDGE_RELEASE | 58 |
| PROMOTER_PLEDGE | 50 |
| CHANGE_IN_SHAREHOLDING | 48 |
| PROMOTER_TRANSACTION | 50 |
| PREFERENTIAL_ALLOTMENT | 50 |
| EMPLOYEE_STOCK_OPTION_ALLOTMENT | 45 |
| CAPITAL_ALLOTMENT | 42 |
| WARRANT_ALLOTMENT | 48 |
| MATERIAL_ORDER | 66 |
| ORDER | 48 |
| MATERIAL_CONTRACT | 65 |
| CONTRACT | 48 |
| MATERIAL_LITIGATION | 55 |
| LITIGATION | 45 |
| FINANCIAL_RESULTS | 48 |
| BOARD_MEETING | 45 |
| BOARD_MEETING_OUTCOME | 46 |
| CREDIT_RATING | 42 |
| RELATED_PARTY_TRANSACTION | 42 |
| REGULATION_30_DISCLOSURE | 36 |
| INVESTOR_PRESENTATION | 35 |
| EARNINGS_CALL | 35 |
| SHAREHOLDING_PATTERN | 34 |
| PRESS_RELEASE | 32 |
| REGULATION_32_DEVIATION | 28 |
| TRADING_WINDOW | 22 |
| GENERAL_UPDATE | 22 |
| ROUTINE_CORPORATE_ANNOUNCEMENT | 22 |

A filing that matches no rule is classified as `OTHER` with severity INFO.

Special cases:

- **ESOP allotments** score at least 45, or 53 when the text mentions material, significant, substantial or dilutive allotment.
- **Regulation 32** statements score 28. They score 45 when the text describes a material deviation or misuse of proceeds, and 55 when it mentions fraud, default, regulatory action or a qualified opinion. An explicitly routine statement stays at 28.
- When a more specific rule fires with a generic one, the generic one is dropped: `PROMOTER_PLEDGE_RELEASE` removes `PROMOTER_PLEDGE`, and `SHAREHOLDING_PATTERN` removes `CHANGE_IN_SHAREHOLDING`.
- The highest-scoring rule determines the event type.
- A match is ignored when it is preceded by "risk of", "potential", "possible", "may be", "could be", "no evidence of", "denies" or "denied".

---

# 24. Filing Score Bonuses

Two additional contextual bonuses can apply.

## Subject bonus

If the rule's pattern is also found in the filing subject:

```text
+8
```

## Filing type bonus

If a word longer than three letters from the event name (for example "dividend" for `DIVIDEND`) appears in the filing type:

```text
+4
```

Therefore:

```text
filing_score =
    base_rule_score
    + subject_bonus
    + filing_type_bonus
    + adverse_combination_bonuses
```

The final filing score is capped at 100.

---

# 25. Combined Adverse Filing Signals

The filing classifier also detects combinations that are more significant together than individually.

## Profit pressure + guidance cut

```text
+33
```

Enough on its own to push most events over the CRITICAL threshold.

## Investigation + management exit

```text
+12
```

## Multiple adverse rule hits

When at least two adverse filing rules are triggered (FRAUD, INSOLVENCY, BANKRUPTCY, DEFAULT, REGULATORY_BAN, MAJOR_REGULATORY_ACTION, AUDITOR_QUALIFICATION, CEO_RESIGNATION, CFO_RESIGNATION, MAJOR_INVESTIGATION, RATING_DOWNGRADE, PROMOTER_PLEDGE, SIGNIFICANT_PROMOTER_PLEDGE):

```text
+10
```

Final filing score:

```text
filing_score = min(calculated_score, 100)
```

This allows the classifier to recognize compound corporate events instead of treating each keyword in isolation.

---

# 26. Filing Severity

The filing score is converted to a filing severity.

| Filing score | Severity |
|---:|---|
| >= 81 | CRITICAL |
| 61–80 | HIGH |
| 41–60 | MEDIUM |
| 21–40 | LOW |
| < 21 | INFO |

---

# 27. Filing Severity → Shared Portfolio Score

Corporate filings are converted into the shared Portfolio News score model using:

| Filing severity | Shared score |
|---|---:|
| INFO | 20 |
| LOW | 30 |
| MEDIUM | 50 |
| HIGH | 70 |
| CRITICAL | 90 |

This allows normal news and corporate filings to enter the same Portfolio News architecture.

The filing then goes through:

- portfolio matching,
- event clustering,
- confidence/source aggregation,
- portfolio alert scoring,
- notification tiering.

---

# 28. Filing Materiality

Corporate filing materiality is mapped from the filing severity:

| Filing severity | Materiality | Impact level |
|---|---|---|
| CRITICAL | Critical | critical |
| HIGH | High | high |
| MEDIUM | Moderate | moderate |
| LOW | Low | low |
| INFO | Trivial | very low |

The purpose is to expose the material significance of the corporate event in the same language used by the general Portfolio News system.

---

# 29. Corporate Filing Matching

A filing can be matched to portfolio assets using identifiers such as:

- ISIN
- Security symbol
- BSE code
- Company name

The filing can then be associated with:

- portfolio holdings,
- users holding the security,
- watchlist entries where supported.

This makes a corporate announcement portfolio-aware rather than simply displaying a global exchange feed.

---

# 30. Market Session Context

Corporate filing processing also determines the market session context from the publication time, using `market.open` (09:15) and `market.close` (15:30) in `market.timezone` (Asia/Kolkata):

- Pre-market
- Market-hours
- Post-market
- Weekend

Exchange holidays are not detected.

This context is included in the filing explanation/reasoning.

It provides useful timing information without requiring an AI model.

---

# 31. Unusual Activity Calculation

The news agent can identify unusually high news activity for a holding.

The current deterministic conditions are:

The settings come from `news.unusual_activity` (`recent_hours` 24, `baseline_days` 30, `minimum_recent_count` 5, `baseline_multiplier` 2.5).

### Recent activity requirement

At least:

```text
5 matches in the last 24 hours
```

### Baseline comparison

The baseline is the number of matches in the previous 30 days (excluding the last 24 hours) divided by 29 days. Recent activity must be at least:

```text
2.5 × baseline daily average
```

Conceptually:

```text
threshold = max(5, 2.5 × baseline_daily_average)
unusual_activity = recent_match_count >= threshold
```

This is informational rather than an independent financial recommendation.

It is intended to answer:

> “Is there substantially more news activity around this holding than is normal?”

---

# 32. Why the System Uses Multiple Scores

A single score would create several problems.

For example:

- A highly negative article about a company with a 0.5% portfolio allocation may not deserve an urgent push.
- A moderately important event involving a 30% portfolio allocation may deserve immediate attention.
- A fresh exchange filing may be more actionable than a week-old commentary article.
- Multiple reputable sources covering the same event provide stronger evidence than one weak source.
- A broad sector article should not be treated as equivalent to a direct company announcement.

Therefore the system deliberately separates:

```text
Match
Relevance
Sentiment
Category
Impact
Materiality
Confidence
Recency
Portfolio exposure
Source quality
Alert score
Notification tier
Unusual activity
```

---

# 33. Complete Mathematical Chain

For general news, the conceptual pipeline is:

```text
Article
  ↓
Holding Match Score
  ↓
Relevance Score
  ↓
Sentiment + Category
  ↓
Impact Score
  ↓
Impact Level + Materiality
  ↓
Confidence
  ↓
Portfolio Weight
  ↓
Source Quality Weight
  ↓
Recency Weight
  ↓
Portfolio Alert Score
  ↓
Minimum Threshold
  ↓
Notification Tier
```

The central portfolio calculation is:

```text
Portfolio Alert Score =
    Impact Score
    × Portfolio Weight
    × Confidence
    × Source Quality Weight
    × Recency Weight
```

where:

```text
Portfolio Weight = portfolio_weight_percent / 100
```

and the final result is clamped to 0–100.

---

# 34. Worked Portfolio Example

Assume a company has:

- Impact score = 90
- Portfolio allocation = 20%
- Confidence = 0.90
- Source quality weight = 1.00
- Recency weight = 1.00

Then:

```text
Alert Score =
    90 × 0.20 × 0.90 × 1.00 × 1.00

= 16.20
```

Now assume the same event affects a company with only a 2% allocation:

```text
Alert Score =
    90 × 0.02 × 0.90 × 1.00 × 1.00

= 1.62
```

The same event therefore has very different portfolio importance.

Because the default minimum alert score is 2.0:

- 16.20 → qualifies.
- 1.62 → falls below the default alert threshold.

This demonstrates why portfolio allocation is an essential part of the scoring model.

---

# 35. Important Design Principles

## Deterministic

The same input should produce the same classification and score.

## Zero-cost

The Portfolio News intelligence path does not require a paid AI/LLM API.

## Portfolio-aware

News importance is adjusted according to actual portfolio exposure.

## Source-aware

Source quality affects confidence/alert scoring.

## Recency-aware

Newer events receive stronger urgency.

## Event-aware

Multiple reports about the same event are clustered.

## Filing-aware

Exchange/company filings are classified separately and then integrated into the same shared Portfolio News model.

## Notification-aware

Storage and immediate notification are intentionally separated.

## Conservative

Weak or broad signals should not automatically create high-priority portfolio alerts.

---

# 36. Configuration Values Relevant to Scoring

Current/default configuration includes:

```text
NEWS_MONITOR_MIN_RELEVANCE_SCORE = 30
NEWS_MONITOR_MIN_ALERT_SCORE = 2.0
NEWS_EVENT_CLUSTER_WINDOW = 3
NEWS_NOTIFICATION_COOLDOWN = 86400
```

Corporate filing ingestion in the scheduler is feature controlled. Defaults in the code when the variables are unset:

```text
NEWS_CORPORATE_FILINGS_ENABLED = True
FILING_INTELLIGENCE_ENABLED = true   (backend/.env.example sets False)
NEWS_NSE_FILINGS_ENABLED = True
NEWS_BSE_FILINGS_ENABLED = True
```

So scheduled NSE ingestion runs by default. BSE runs only when `EXCHANGE_FILING_FEED_URL_BSE` is also set. Set `NEWS_CORPORATE_FILINGS_ENABLED=False` or `FILING_INTELLIGENCE_ENABLED=False` to turn scheduled filing ingestion off.

Other news settings: `NEWS_MONITOR_LOOKBACK_DAYS` (3), `NEWS_MONITOR_MAX_ARTICLES_PER_HOLDING` (15), `NEWS_MONITOR_MAX_BATCH_ARTICLES` (50), `NEWS_MONITOR_ANALYSIS_DELAY_SECONDS` (0) and `NEWS_MONITOR_INTERVAL` (180 seconds between scheduled runs).

---

# 37. What Each Number Means

| Metric | Meaning |
|---|---|
| Holding Match Score | How strongly the article belongs to a holding |
| Relevance Score | How relevant the article is to the portfolio/news query |
| Sentiment | Direction of the article's tone |
| Impact Score | Generic significance of the event |
| Impact Level | Human-readable severity of impact |
| Materiality | How materially important the event is |
| Confidence | Confidence in the deterministic interpretation |
| Portfolio Weight | Portion of the portfolio exposed to the holding |
| Source Quality | Reliability contribution of the source |
| Recency Weight | Urgency contribution from article age |
| Alert Score | Final portfolio-specific importance |
| Notification Tier | Whether/how aggressively to notify |
| Unusual Activity | Whether news volume is abnormally high |

---

# 38. Key Distinction: Impact vs Alert Score

This is the most important conceptual distinction in the system.

### Impact Score

```text
“How important is this event?”
```

### Alert Score

```text
“How important is this event for this portfolio?”
```

Therefore:

```text
High Impact ≠ automatically High Portfolio Alert
```

A high-impact event affecting a tiny portfolio position may have a modest alert score.

Conversely:

```text
Moderate Impact × Large Portfolio Weight
```

can produce a meaningful portfolio alert.

---

# 39. Current Limitations

The scoring model is intentionally deterministic and therefore has limitations.

It does not perform:

- semantic LLM interpretation,
- probabilistic financial reasoning,
- analyst-level fundamental valuation,
- automatic causal inference,
- full article understanding when the provider only exposes a headline/snippet,
- prediction of future stock returns.

For Google News RSS, the system generally works from the information made available by the feed, such as headline, publisher and description/snippet. Full article content is not guaranteed.

Corporate filing intelligence similarly depends on the configured authorized filing/feed source.

The system should therefore be interpreted as a **portfolio news prioritization engine**, not an autonomous investment decision-maker.

---

# 40. Summary

The Portfolio News Agent uses a layered deterministic calculation model:

```text
Portfolio-aware query
        ↓
Holding Match
        ↓
Relevance
        ↓
Sentiment / Category
        ↓
Impact
        ↓
Materiality / Severity
        ↓
Confidence
        ↓
Portfolio Exposure
        ↓
Source Quality
        ↓
Recency
        ↓
Portfolio Alert Score
        ↓
Threshold
        ↓
Notification
```

Corporate filings add a dedicated deterministic filing-classification layer before entering this shared pipeline.

The central objective is to prioritize **the news that matters most to the actual portfolio**, rather than simply ranking news by how dramatic a headline looks.


---

# Relevance gating and explanations (rule-based analyzer)

- **Word-boundary matching.** Keyword rules match whole words (with simple endings such as "fined"), so "fine" no longer matches "refinery" and "eps" no longer matches "steps".
- **Negation.** A risk or sentiment phrase preceded within three words by "no", "not", "denies", "without" and similar is ignored (e.g. "denies fraud claims").
- **Relevance requires naming the holding.** An article is relevant only if its headline/snippet names the holding (name, alias, symbol, ISIN or AMC) or, for funds, a disclosed underlying stock. Stories that do not are scored below the relevance threshold and kept hidden.
- **Sector/macro context is off by default.** Set `news.allow_sector_context` to `true` (in `pwms_config.json`, or via `PWMS_CONFIG_OVERRIDES='{"news":{"allow_sector_context":true}}'`) to show sector and macro stories that never name the holding. The matcher accepts them at score 50 only when this is enabled.
- **Portfolio-aware explanation.** `reason`, `portfolio_implication` and `interpretation` now state why the article was selected, the holding's share of the portfolio and its value, and a category-specific consequence. Fund exposure through an underlying stock is labelled an indirect estimate based on the last disclosed holdings.

## Event deduplication safeguards

The News Agent normalizes article URLs before comparing candidates and uses event-specific tokens when clustering likely duplicate coverage. Generic action words alone should not be enough to merge two stories, helping reduce false matches between distinct events that use similar market language.

These checks are heuristic: alternate URLs, syndicated articles, and genuinely separate events with similar wording can still be misclassified. Review source links and event details when a cluster looks questionable.

Run the focused and full backend regression checks from `backend/`:

```bash
python manage.py test portfolio_news filing_intelligence
python manage.py test
```

The repository has no pytest configuration, so use Django's test runner. Passing tests do not prove that live feeds or deployment configuration work; verify those separately.
