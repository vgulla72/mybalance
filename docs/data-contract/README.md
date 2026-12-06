# myBalance import data contract (v1)

This is the generic format myBalance imports. Real-app formats (Apple Health, .ics, food apps)
are converted to it by their own parsers in M4. Every metric is defined in
[`config/metrics.yaml`](../../config/metrics.yaml); any metric id there is accepted.

## Rules

- **One row per reading.** Several readings for the same metric on the same day are fine; they
  are combined on read using the metric's `aggregation` (steps are summed, blood pressure is
  averaged, sleep score keeps the last reading, first meeting start keeps the earliest).
- **`date`** is an ISO local date, `YYYY-MM-DD`. Overnight metrics (`sleep_score`,
  `resting_hr`) use the **wake-up date**: the night of Monday into Tuesday is Tuesday.
- **`value`** is a number, except time-of-day metrics (`value_type: time`, such as
  `first_start` and `last_end`), which are `HH:MM` in 24-hour time and are stored as minutes
  after midnight. `bedtime` (and `last_meal_time`) may pass midnight: write `25:30` for 1:30 AM
  the next morning.
- **`source`** is optional. It defaults to `csv` or `json` by file type. When two sources give
  the same metric on the same date, the higher-priority source wins:
  `manual > apple_health > mfp > healthifyme > csv > json > sample`.
- Re-importing the same source for the same metric and date **replaces** the earlier readings, so
  importing a file twice doesn't double-count.

## Validation

Each row is checked and either loaded or skipped with a reason. Skipped rows never stop the
import. The import report lists rows read, loaded and skipped, grouped by reason:

| Reason | Example |
|---|---|
| `unknown metric` | `mood` isn't in the registry |
| `bad date` | `03/02/2026` instead of `2026-03-02` |
| `bad value` | `abc` for a number, `8.30pm` for a time |
| `missing value` / `missing metric_id` | empty cell |
| `out of range` | `-5` steps (outside the metric's `plausible_range`) |

## Long CSV

Header `date,metric_id,value[,source]`. Example with every metric kind
(daily, sparse lab/vital, work context including a time-of-day value):

```csv
date,metric_id,value,source
2026-03-02,sleep_score,78,
2026-03-02,resting_hr,58,
2026-03-02,steps,4200,
2026-03-02,steps,3100,
2026-03-02,protein,42,
2026-03-02,protein,35,
2026-03-02,bp_systolic,124,
2026-03-02,bp_systolic,118,
2026-03-02,bp_diastolic,79,
2026-03-02,hba1c,5.6,
2026-03-02,fasting_glucose,96,
2026-03-02,meetings_count,7,
2026-03-02,meeting_hours,5.5,
2026-03-02,first_start,08:30,
2026-03-02,last_end,18:45,
2026-03-02,back_to_back_blocks,2,
2026-03-02,steps,9800,apple_health
```

## JSON

```json
{
  "observations": [
    {"date": "2026-03-02", "metric_id": "sleep_score", "value": 78},
    {"date": "2026-03-02", "metric_id": "vo2_max", "value": 41.5},
    {"date": "2026-03-02", "metric_id": "calories", "value": 650},
    {"date": "2026-03-02", "metric_id": "calories", "value": 900, "source": "mfp"},
    {"date": "2026-03-02", "metric_id": "first_start", "value": "09:00"},
    {"date": "2026-03-02", "metric_id": "meetings_count", "value": 6}
  ]
}
```

## Work location (`locations.csv`)

One row per date saying where the person worked, so work-context metrics are computed in local
time. `location` is a lowercase label (`seattle`, `korea`, `india`, `travel`, `other`, or your
own); `timezone` is an IANA name.

```locations
date,location,timezone
2026-03-01,seattle,America/Los_Angeles
2026-03-02,travel,Asia/Seoul
2026-03-03,korea,Asia/Seoul
2026-03-17,india,Asia/Kolkata
```

Meetings are stored once in their own timezone. A 9:00 AM KST meeting shows on a Seattle date as
4:00 PM the previous day (5:00 PM during US daylight saving), on an India date as 5:30 AM, and on a
Korea date as 9:00 AM. `workday_outside_hours` counts meeting time outside 8 AM to 7 PM local.

## Storage

Locations go into `day_context` (`date`, `location`, `timezone`, `source`).
Readings go into the SQLite `observation` table (`date`, `metric_id`, `value`, `source`,
`import_id`). Each import adds an `import_log` row with counts and the full report as JSON.
The database lives in `data/mybalance.sqlite`, which is git-ignored.
