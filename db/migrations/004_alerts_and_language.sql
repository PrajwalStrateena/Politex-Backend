/* =====================================================================
   004 – Alert rules that close themselves, keywords in English letters
   usp_run_alert_rules now also closes an alert when its reason is gone:
   a ward and category no longer rising, a due date moved later, a
   complaint updated after "no follow-up" was raised. Before this, an
   open rising alert silenced that ward and category for good.
   Category keywords gain Marathi typed in English letters (pani, rasta,
   vij …) so imported text like "gavat pani nahi" finds its category.
   Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 004_alerts_and_language.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

/* Raises alerts, and closes the ones whose reason is gone. Run every hour from the backend scheduler or a
   SQL Agent job. @as_of lets you replay the rules for a past date (tests, sample data). */
CREATE OR ALTER PROCEDURE dbo.usp_run_alert_rules
  @as_of DATETIME2(0) = NULL
AS
BEGIN
  SET NOCOUNT ON;
  SET @as_of = COALESCE(@as_of, SYSUTCDATETIME());

  -- 1. Rising complaint counts per ward and category
  DECLARE @rule VARCHAR(40), @days INT, @pct INT, @min INT, @sev VARCHAR(10);
  -- tempdb may use another collation than this database
  CREATE TABLE #rising (ward_code VARCHAR(40) COLLATE DATABASE_DEFAULT NOT NULL,
                        category_code VARCHAR(32) COLLATE DATABASE_DEFAULT NOT NULL,
                        cur INT NOT NULL, prev INT NOT NULL);
  DECLARE rules CURSOR LOCAL FAST_FORWARD FOR
    SELECT code, window_days, threshold_pct, min_count, severity
    FROM dbo.alert_rule WHERE active = 1 AND rule_type = 'RISING_COUNT';
  OPEN rules;
  FETCH NEXT FROM rules INTO @rule, @days, @pct, @min, @sev;
  WHILE @@FETCH_STATUS = 0
  BEGIN
    TRUNCATE TABLE #rising;
    INSERT INTO #rising (ward_code, category_code, cur, prev)
    SELECT ward_code, category_code, cur, prev
    FROM (
      SELECT w.ward_code, c.category_code,
             SUM(CASE WHEN c.received_at >  DATEADD(DAY, -@days, @as_of) THEN 1 ELSE 0 END) AS cur,
             SUM(CASE WHEN c.received_at <= DATEADD(DAY, -@days, @as_of) THEN 1 ELSE 0 END) AS prev
      FROM dbo.complaint c
      CROSS APPLY dbo.fn_geo_ward(c.geo_code) w
      WHERE c.received_at >  DATEADD(DAY, -2 * @days, @as_of)
        AND c.received_at <= @as_of
      GROUP BY w.ward_code, c.category_code
    ) k
    WHERE k.cur >= @min
      AND k.cur * 100 >= k.prev * (100 + @pct);

    INSERT INTO dbo.alert (rule_code, severity, title, detail, geo_code, category_code, metric_value, baseline_value, raised_at)
    SELECT @rule, @sev,
           LEFT(N'Rising complaints: ' + cat.name_en + N' – ' + g.name_en, 200),
           CONCAT(k.cur, N' complaints in the last ', @days, N' days vs ', k.prev,
                  N' in the ', @days, N' days before'),
           k.ward_code, k.category_code, k.cur, k.prev, @as_of
    FROM #rising k
    JOIN dbo.geo_node g ON g.code = k.ward_code
    JOIN dbo.complaint_category cat ON cat.code = k.category_code
    WHERE NOT EXISTS (SELECT 1 FROM dbo.alert a
                      WHERE a.rule_code = @rule AND a.geo_code = k.ward_code
                        AND a.category_code = k.category_code AND a.resolved_at IS NULL);

    -- No longer rising: close it, so the next rise raises a new alert
    UPDATE a SET resolved_at = @as_of
    FROM dbo.alert a
    WHERE a.rule_code = @rule AND a.resolved_at IS NULL AND a.raised_at <= @as_of
      AND NOT EXISTS (SELECT 1 FROM #rising k WHERE k.ward_code = a.geo_code AND k.category_code = a.category_code);

    FETCH NEXT FROM rules INTO @rule, @days, @pct, @min, @sev;
  END;
  CLOSE rules; DEALLOCATE rules;
  DROP TABLE #rising;

  -- 2. SLA breached (open complaint past due date). A complaint reopened, or due again after its date moved,
  --    gets a new alert once the earlier one is closed.
  INSERT INTO dbo.alert (rule_code, severity, title, detail, geo_code, category_code, complaint_id, metric_value, raised_at)
  SELECT r.code, r.severity,
         LEFT(N'Overdue: ' + c.ticket_no + N' – ' + cat.name_en, 200),
         CONCAT(N'Due ', FORMAT(c.due_at, 'dd MMM yyyy HH:mm'), N', ',
                DATEDIFF(HOUR, c.due_at, @as_of), N' h overdue with ', d.name_en),
         c.geo_code, c.category_code, c.complaint_id, DATEDIFF(HOUR, c.due_at, @as_of), @as_of
  FROM dbo.alert_rule r
  JOIN dbo.complaint c ON c.due_at < @as_of AND c.received_at <= @as_of
  JOIN dbo.complaint_status s ON s.code = c.status_code AND s.is_open = 1
  JOIN dbo.complaint_category cat ON cat.code = c.category_code
  JOIN dbo.department d ON d.code = c.department_code
  WHERE r.active = 1 AND r.rule_type = 'SLA_BREACH'
    AND NOT EXISTS (SELECT 1 FROM dbo.alert a WHERE a.rule_code = r.code AND a.complaint_id = c.complaint_id
                    AND a.resolved_at IS NULL);

  -- Due date moved later (priority changed): no longer overdue
  UPDATE a SET resolved_at = @as_of
  FROM dbo.alert a
  JOIN dbo.alert_rule r ON r.code = a.rule_code AND r.rule_type = 'SLA_BREACH'
  JOIN dbo.complaint c ON c.complaint_id = a.complaint_id
  WHERE a.resolved_at IS NULL AND (c.due_at IS NULL OR c.due_at >= @as_of);

  -- 3. Stale: open complaint with no event for N days
  INSERT INTO dbo.alert (rule_code, severity, title, detail, geo_code, category_code, complaint_id, metric_value, raised_at)
  SELECT r.code, r.severity,
         LEFT(N'No follow-up: ' + c.ticket_no + N' – ' + cat.name_en, 200),
         CONCAT(N'No update for ', DATEDIFF(DAY, ev.last_at, @as_of), N' days (status: ', s.name_en, N')'),
         c.geo_code, c.category_code, c.complaint_id, DATEDIFF(DAY, ev.last_at, @as_of), @as_of
  FROM dbo.alert_rule r
  JOIN dbo.complaint c ON c.received_at <= @as_of
  JOIN dbo.complaint_status s ON s.code = c.status_code AND s.is_open = 1
  JOIN dbo.complaint_category cat ON cat.code = c.category_code
  CROSS APPLY (SELECT MAX(e.created_at) AS last_at FROM dbo.complaint_event e
               WHERE e.complaint_id = c.complaint_id AND e.created_at <= @as_of) ev
  WHERE r.active = 1 AND r.rule_type = 'STALE_STATUS'
    AND ev.last_at < DATEADD(DAY, -r.stale_days, @as_of)
    AND NOT EXISTS (SELECT 1 FROM dbo.alert a WHERE a.rule_code = r.code AND a.complaint_id = c.complaint_id
                    AND a.resolved_at IS NULL);

  -- Someone followed up (a note, call or status change after the alert): close it
  UPDATE a SET resolved_at = @as_of
  FROM dbo.alert a
  JOIN dbo.alert_rule r ON r.code = a.rule_code AND r.rule_type = 'STALE_STATUS'
  WHERE a.resolved_at IS NULL
    AND EXISTS (SELECT 1 FROM dbo.complaint_event e
                WHERE e.complaint_id = a.complaint_id AND e.created_at > a.raised_at AND e.created_at <= @as_of);

  -- Close alerts whose complaint is no longer open
  UPDATE a SET resolved_at = @as_of
  FROM dbo.alert a
  JOIN dbo.complaint c ON c.complaint_id = a.complaint_id
  JOIN dbo.complaint_status s ON s.code = c.status_code AND s.is_open = 0
  WHERE a.resolved_at IS NULL;
END;
GO

-- Marathi typed in English letters, for suggesting a category from imported text. Words already there are skipped.
DECLARE @kw TABLE (code VARCHAR(32), word NVARCHAR(60));
INSERT INTO @kw (code, word) VALUES
  ('CAT-AGRI-PUMP', N'vij'), ('CAT-AGRI-PUMP', N'veej'), ('CAT-AGRI-PUMP', N'shetipump'), ('CAT-AGRI-PUMP', N'motor'),
  ('CAT-CANAL', N'kalva'), ('CAT-CANAL', N'kalwa'), ('CAT-CANAL', N'avartan'), ('CAT-CANAL', N'aavartan'),
  ('CAT-CERTIFICATE', N'dakhla'), ('CAT-CERTIFICATE', N'dakhala'), ('CAT-CERTIFICATE', N'pramanpatra'),
  ('CAT-CROP-INSURANCE', N'pik vima'), ('CAT-CROP-INSURANCE', N'peek vima'), ('CAT-CROP-INSURANCE', N'pikvima'),
  ('CAT-CULVERT', N'pul'), ('CAT-CULVERT', N'mori'),
  ('CAT-FERFAR', N'ferphar'), ('CAT-FERFAR', N'varas'),
  ('CAT-HEALTH', N'davakhana'), ('CAT-HEALTH', N'dawakhana'), ('CAT-HEALTH', N'rugnalay'), ('CAT-HEALTH', N'arogya'),
  ('CAT-JJM', N'nal yojana'), ('CAT-JJM', N'jal jivan'),
  ('CAT-LADKI-BAHIN', N'ladki bahin'), ('CAT-LADKI-BAHIN', N'hapta'),
  ('CAT-PIPELINE', N'galti'), ('CAT-PIPELINE', N'galati'), ('CAT-PIPELINE', N'jalvahini'),
  ('CAT-RATION', N'reshan'), ('CAT-RATION', N'rashan'), ('CAT-RATION', N'shidhapatrika'),
  ('CAT-ROAD', N'rasta'), ('CAT-ROAD', N'raste'), ('CAT-ROAD', N'rastya'), ('CAT-ROAD', N'khadde'), ('CAT-ROAD', N'sadak'),
  ('CAT-SATBARA', N'utara'), ('CAT-SATBARA', N'saatbara'),
  ('CAT-TRANSFORMER', N'rohitra'), ('CAT-TRANSFORMER', N'dipi'),
  ('CAT-WATER', N'pani'), ('CAT-WATER', N'paani'), ('CAT-WATER', N'tankar');

UPDATE c SET keywords = LEFT(CONCAT(c.keywords, CASE WHEN c.keywords > N'' THEN N',' END, n.words), 500)
FROM dbo.complaint_category c
JOIN (SELECT k.code, STRING_AGG(k.word, N',') AS words
      FROM @kw k JOIN dbo.complaint_category cc ON cc.code = k.code
      WHERE NOT EXISTS (SELECT 1 FROM STRING_SPLIT(COALESCE(cc.keywords, N''), N',') s
                        WHERE LTRIM(RTRIM(s.value)) = k.word)
      GROUP BY k.code) n ON n.code = c.code;
GO

UPDATE dbo.app_setting SET setting_value = '2.3.0' WHERE setting_key = 'schema_version';
GO
