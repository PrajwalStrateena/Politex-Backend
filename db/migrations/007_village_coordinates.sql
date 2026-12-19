/* =====================================================================
   007 – Village coordinates (ward map)
   Points for the villages that OpenStreetMap or Wikidata name the same way
   inside Sangamner taluka (exact name or a near-identical spelling; two
   places on one point were left out). 16 of 150: the rest are entered under
   Masters → Geography (latitude / longitude) or come with the boundary
   files (tracker G01). Only empty coordinates are filled. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 007_village_coordinates.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

MERGE dbo.data_source AS t
USING (VALUES
  (7, N'OpenStreetMap: village points (Nominatim search)', N'OpenStreetMap contributors (ODbL)',
   N'https://www.openstreetmap.org/copyright', '2026-12-18', N'Latitude / longitude of 13 villages and Sangamner town'),
  (8, N'Wikidata: village coordinates (P625)', N'Wikidata (CC0)', N'https://www.wikidata.org/',
   '2026-12-18', N'Latitude / longitude of 3 villages')
) AS s (source_id, title, publisher, url, retrieved_on, notes)
ON t.source_id = s.source_id
WHEN NOT MATCHED THEN INSERT (source_id, title, publisher, url, retrieved_on, notes)
  VALUES (s.source_id, s.title, s.publisher, s.url, s.retrieved_on, s.notes);
GO

UPDATE g SET latitude = v.lat, longitude = v.lon, updated_at = SYSUTCDATETIME()
FROM dbo.geo_node g
JOIN (VALUES
  ('VIL-AKALAPUR', 19.278253, 74.204082),  -- Akalapur · https://www.openstreetmap.org/node/3224654544
  ('VIL-BOTA', 19.257005, 74.144101),  -- Bota · https://www.openstreetmap.org/node/2213151068
  ('VIL-GHARGON', 19.322733, 74.171309),  -- Ghargaon · https://www.openstreetmap.org/node/2213151069
  ('VIL-GHULEWADI', 19.601555, 74.193456),  -- Ghulewadi · https://www.openstreetmap.org/node/3189624674
  ('VIL-JORVEE', 19.542869, 74.278026),  -- Jorve · https://www.openstreetmap.org/node/3224627662
  ('VIL-KAKADWADI', 19.7116, 74.2792),  -- Kakadwadi · https://www.wikidata.org/wiki/Q107222674
  ('VIL-KANOLI', 19.5291, 74.295),  -- Kanoli · https://www.wikidata.org/wiki/Q107439593
  ('VIL-KHARSHINDE', 19.4628, 74.4233),  -- Kharshinde · https://www.wikidata.org/wiki/Q107222819
  ('VIL-LOHARE', 19.636482, 74.388645),  -- Lohare · https://www.openstreetmap.org/node/3224627663
  ('VIL-MANDVE-BK', 19.337094, 73.912536),  -- Mandwe · https://www.openstreetmap.org/node/13717771186
  ('VIL-NIMON', 19.711021, 74.193516),  -- Nimon · https://www.openstreetmap.org/node/3019801146
  ('VIL-PIMPARNE', 19.517662, 74.278319),  -- Pimparne · https://www.openstreetmap.org/node/14210702512
  ('VIL-SHIBLAPUR', 19.494027, 74.361137),  -- Shibalapur · https://www.openstreetmap.org/node/14210650273
  ('VIL-WAGHAPUR', 19.413928, 74.027173),  -- Waghapur · https://www.openstreetmap.org/node/3224796671
  ('VIL-WANKUTE', 19.294249, 74.452236),  -- Wankute · https://www.openstreetmap.org/node/3188252627
  ('VIL-WARVANDI', 19.421937, 74.378816)   -- Varvandi · https://www.openstreetmap.org/node/2980704610
) AS v (code, lat, lon) ON v.code = g.code
WHERE g.latitude IS NULL AND g.longitude IS NULL;
GO

UPDATE dbo.app_setting SET setting_value = '2.6.0' WHERE setting_key = 'schema_version';
GO
