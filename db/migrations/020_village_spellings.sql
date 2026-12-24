/* =====================================================================
   020 – Village spellings of AC 217
   English names of AC 217 villages corrected to the spelling of their
   Marathi name on the Collector's AC 217 map (e.g. "Wadgoan Landga" ->
   "Wadgaon Landga", "Khare" -> "Karhe", "Kouthe Malkapur" -> "Kauthe
   Malkapur"). The old spelling is kept in dbo.geo_alias (EN), so imports
   and searches that use it still find the village. Codes do not change.
   Only a name still spelled the old way is changed. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 020_village_spellings.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

DECLARE @fix TABLE (code VARCHAR(40) PRIMARY KEY, old_name NVARCHAR(150), new_name NVARCHAR(150));
INSERT INTO @fix (code, old_name, new_name) VALUES
  ('VIL-DEVKAVTHE', N'Devkavthe', N'Devkauthe'),
  ('VIL-PAREGAON-BK', N'Paregaon Bk', N'Paregaon Bk.'),
  ('VIL-KHARE', N'Khare', N'Karhe'),
  ('VIL-PIMPLE', N'Pimple', N'Pimpale'),
  ('VIL-TALEGOAN', N'Talegoan', N'Talegaon'),
  ('VIL-WADZARI-BK', N'Wadzari Bk', N'Wadzari Bk.'),
  ('VIL-WADZARI-KD', N'Wadzari Kd', N'Wadzari Kh.'),
  ('VIL-TIGOAN', N'Tigoan', N'Tigaon'),
  ('VIL-PAREGOAN-KD', N'Paregoan Kd', N'Paregaon Kh.'),
  ('VIL-NIMGOAN-BHOJAPUR', N'Nimgoan Bhojapur', N'Nimgaon Bhojapur'),
  ('VIL-KANJAPUR', N'Kanjapur', N'Khanjapur'),
  ('VIL-MENDHAWAN', N'Mendhawan', N'Mendhwan'),
  ('VIL-KOKANGOAN', N'Kokangoan', N'Kokangaon'),
  ('VIL-MALEGOAN-HAVELI', N'Malegoan Haveli', N'Malegaon Haveli'),
  ('VIL-WADGOANPAN', N'Wadgoanpan', N'Wadgaon Pan'),
  ('VIL-WADGOAN-LANDGA', N'Wadgoan Landga', N'Wadgaon Landga'),
  ('VIL-PIMPALGAON-KONZIRA', N'Pimpalgaon konzira', N'Pimpalgaon Konzira'),
  ('VIL-DHANDARPHAL-BK', N'Dhandarphal Bk', N'Dhandarphal Bk.'),
  ('VIL-MANGLAPUR', N'Manglapur', N'Mangalapur'),
  ('VIL-KASARADUMALA', N'Kasaradumala', N'Kasara Dumala'),
  ('VIL-JAKHORI', N'Jakhori', N'Jakhuri'),
  ('VIL-DEVGOAN', N'Devgoan', N'Devgaon'),
  ('VIL-SANGAMNER-KD', N'Sangamner Kd', N'Sangamner Kh.'),
  ('VIL-KHANDGOAN', N'Khandgoan', N'Khandgaon'),
  ('VIL-DHANDARPHAL-KD', N'Dhandarphal Kd', N'Dhandarphal Kh.'),
  ('VIL-NIMGOAN-BK', N'Nimgoan Bk', N'Nimgaon Bk.'),
  ('VIL-NIMGOAN-KD', N'Nimgoan Kd', N'Nimgaon Kh.'),
  ('VIL-SHIRASGOAN-DHUPE', N'Shirasgoan Dhupe', N'Shirasgaon'),
  ('VIL-SAWARGOAN-TAL', N'Sawargoan Tal', N'Sawargaon Tal'),
  ('VIL-WARVANDI', N'Warvandi', N'Warwandi'),
  ('VIL-KOUTHE-MALKAPUR', N'Kouthe Malkapur', N'Kauthe Malkapur'),
  ('VIL-RANKHAMBWADI', N'Rankhambwadi', N'Rankhamb'),
  ('VIL-KARJULEPATHAR', N'Karjulepathar', N'Karjule Pathar'),
  ('VIL-SHINDEWADI', N'Shindewadi', N'Shendewadi'),
  ('VIL-JAMBUT-BK', N'Jambut Bk', N'Jambut Bk.'),
  ('VIL-JAMBHUL-WADI', N'Jambhul Wadi', N'Jambhulwadi'),
  ('VIL-MANDVE-BK', N'Mandve Bk', N'Mandave Bk.');

-- Keep the old spelling as an alias first, so nothing that used it stops matching
INSERT INTO dbo.geo_alias (geo_code, alias, lang_code)
SELECT f.code, f.old_name, 'EN'
FROM @fix f JOIN dbo.geo_node g ON g.code = f.code
WHERE NOT EXISTS (SELECT 1 FROM dbo.geo_alias a WHERE a.geo_code = f.code AND a.alias = f.old_name);

UPDATE g SET name_en = f.new_name, updated_at = SYSUTCDATETIME()
FROM dbo.geo_node g JOIN @fix f ON f.code = g.code
WHERE g.name_en = f.old_name;
GO

UPDATE dbo.app_setting SET setting_value = '2.20.0' WHERE setting_key = 'schema_version';
GO
