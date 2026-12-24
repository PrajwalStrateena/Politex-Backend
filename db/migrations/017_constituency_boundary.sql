/* =====================================================================
   017 – Constituency boundary (Voter map)
   The outline of AC 217 Sangamner from DataMeet's assembly constituency
   map, which was taken from ECI's polling station locations site
   (psleci.nic.in). Record 2770 of India_AC.shp: ST_CODE 27, AC_NO 217,
   AC_NAME Sangamner, PC_NAME SHIRDI (SC). 125 points, about 850 km².
   DataMeet notes "some shift in the data": good for a map, not a survey.
   It covers about half of Sangamner tehsil (OpenStreetMap: about
   1,680 km²), as the Akole (216) and Shirdi (218) pages say part of the
   tehsil is theirs. Villages with a point outside it are flagged on the
   Voter map, not removed: which villages belong to AC 217 is to be
   confirmed from the Delimitation Order 2008.
   Only an empty boundary is filled. Safe to run twice.
   Run: sqlcmd -S localhost -E -C -I -f 65001 -d Politex -i 017_constituency_boundary.sql
   ===================================================================== */
SET NOCOUNT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

MERGE dbo.data_source AS t
USING (VALUES
  (9, N'DataMeet: assembly constituency boundaries (India_AC.shp)', N'DataMeet (CC BY 2.5 India), from ECI psleci.nic.in',
   N'https://github.com/datameet/maps/tree/master/assembly-constituencies', '2026-12-22',
   N'Outline of AC 217 Sangamner (record 2770). Some shift in the data, per DataMeet.')
) AS s (source_id, title, publisher, url, retrieved_on, notes)
ON t.source_id = s.source_id
WHEN NOT MATCHED THEN INSERT (source_id, title, publisher, url, retrieved_on, notes)
  VALUES (s.source_id, s.title, s.publisher, s.url, s.retrieved_on, s.notes);
GO

UPDATE dbo.geo_node
SET boundary_geojson = N'{"type":"Polygon","coordinates":[[[74.12072,19.64303],[74.12245,19.61194],[74.11217,19.61029],[74.10799,19.59268],[74.09328,19.58495],[74.06837,19.58131],[74.05713,19.58544],[74.0528,19.58218],[74.05374,19.57335],[74.06297,19.57092],[74.07354,19.55012],[74.08765,19.53849],[74.08583,19.5332],[74.09006,19.52761],[74.08362,19.50964],[74.0666,19.49584],[74.06296,19.50218],[74.04727,19.49162],[74.03866,19.4932],[74.03311,19.48011],[74.02696,19.48343],[74.02121,19.467],[74.02985,19.46829],[74.03483,19.47666],[74.05284,19.47202],[74.05234,19.47683],[74.06748,19.47831],[74.07063,19.4741],[74.06685,19.46149],[74.08162,19.45657],[74.0765,19.44954],[74.08343,19.45054],[74.09066,19.445],[74.09609,19.45627],[74.11558,19.45264],[74.11771,19.46027],[74.1061,19.46816],[74.10995,19.47113],[74.11976,19.46882],[74.11947,19.47961],[74.13867,19.48125],[74.14296,19.47773],[74.14731,19.48067],[74.14327,19.45914],[74.16596,19.4686],[74.18377,19.48389],[74.18723,19.46864],[74.18311,19.46247],[74.19777,19.45269],[74.1944,19.45014],[74.19996,19.43955],[74.19755,19.43251],[74.18669,19.42999],[74.20041,19.40205],[74.19441,19.3927],[74.19893,19.38582],[74.19597,19.35759],[74.20481,19.3623],[74.21889,19.3536],[74.22147,19.35712],[74.23441,19.35676],[74.25507,19.3279],[74.2486,19.32419],[74.24952,19.31254],[74.26796,19.3057],[74.28322,19.31313],[74.27742,19.31504],[74.28357,19.31664],[74.28212,19.32421],[74.29913,19.32827],[74.30627,19.32081],[74.3191,19.32598],[74.32945,19.3178],[74.34584,19.33161],[74.35405,19.32577],[74.35895,19.33213],[74.36925,19.33084],[74.37719,19.32045],[74.38865,19.33244],[74.38903,19.38647],[74.4,19.37841],[74.4391,19.39063],[74.4399,19.41032],[74.4439,19.41526],[74.43669,19.43301],[74.43961,19.45267],[74.43208,19.46017],[74.43568,19.46612],[74.44387,19.46796],[74.44299,19.47629],[74.45137,19.47782],[74.43843,19.48046],[74.43284,19.48733],[74.39374,19.50136],[74.39419,19.50547],[74.38648,19.50729],[74.38153,19.50174],[74.38679,19.52428],[74.35578,19.52355],[74.35661,19.55893],[74.35544,19.56529],[74.34892,19.56918],[74.34098,19.56592],[74.33338,19.57002],[74.31761,19.56491],[74.29179,19.56842],[74.28554,19.5754],[74.25609,19.57497],[74.25473,19.5969],[74.23856,19.59862],[74.23862,19.60376],[74.23393,19.60497],[74.22069,19.6616],[74.21293,19.65574],[74.21442,19.66364],[74.19972,19.6585],[74.17827,19.66733],[74.17663,19.66323],[74.18522,19.65178],[74.17651,19.64806],[74.17726,19.63866],[74.17032,19.6227],[74.1553,19.63835],[74.13055,19.63429],[74.12072,19.64303]]]}', updated_at = SYSUTCDATETIME()
WHERE code = 'AC-217' AND boundary_geojson IS NULL;
GO

UPDATE dbo.app_setting SET setting_value = '2.17.0' WHERE setting_key = 'schema_version';
GO
