-- IMan lane control (ORD-2180): rows IMan files to open or close a lane on the Desktop.
-- The Desktop coordinator runs this in each bounded job. Read only; see roles/iman-lanes.md for what to do with each row.
-- Only Open rows: once a job claims a row it is never returned again, so no lane opens twice.
-- Details is the OPEN brief; Created feeds the filer check in roles/iman-lanes.md.
-- Every Open Desktop row with a lane title is returned, so none is left with nobody: the normal queries leave these out.
-- Problem is NULL when the row fits; otherwise it is the reason the row is set Blocked (roles/iman-lanes.md, "Rows that do not fit").
-- A title fits as "[IMan] OPEN LANE: " or "[IMan] CLOSE LANE: " followed by a name; "[IMan] OPEN LANE:foo" has no space and does not.
-- The name must be 1 to 40 of a-z, A-Z, 0-9 or hyphen, starting with a letter or digit (roles/iman-lanes.md, "The lane name").
-- Both prefixes are checked: the name starts at character 19 after "OPEN" and at 20 after "CLOSE".
-- This collection is the Agent orders data source. Its columns and the option values 'Lane' and 'IMan + agent' were read
-- from the schema that notion-fetch returns for collection://41f074f5-adac-813b-98fe-000b6b8e7180, on 2026-12-13.
SELECT "Order ID", "Order", "Status", "Who", "Details", "Created", url,
       CASE
         WHEN COALESCE("Kind", '') <> 'Lane' THEN 'Kind is not Lane'
         WHEN COALESCE("Who", '') <> 'IMan + agent' THEN 'Who is not IMan + agent'
         WHEN NOT ("Order" LIKE '[IMan] OPEN LANE: _%' OR "Order" LIKE '[IMan] CLOSE LANE: _%')
           OR substr("Order", CASE WHEN "Order" LIKE '[IMan] OPEN%' THEN 19 ELSE 20 END) NOT GLOB '[A-Za-z0-9]*'
           OR substr("Order", CASE WHEN "Order" LIKE '[IMan] OPEN%' THEN 19 ELSE 20 END) GLOB '*[^A-Za-z0-9-]*'
           OR length(substr("Order", CASE WHEN "Order" LIKE '[IMan] OPEN%' THEN 19 ELSE 20 END)) > 40
         THEN 'bad lane name'
       END AS "Problem"
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Agent" = 'Desktop coordinator'
  AND ("Order" LIKE '[IMan] OPEN LANE:%' OR "Order" LIKE '[IMan] CLOSE LANE:%')
  AND "Status" = 'Open'
ORDER BY datetime("Created") ASC
-- Up to 20 rows per job; any more wait for later jobs (41 rows take 3 jobs).
LIMIT 20;
