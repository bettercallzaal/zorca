-- Quick answer read (ORD-2177): rows where Zaal tapped Yes, No, Later or Ask me on his phone.
-- Bind ?1 to the agent name: 'Orca orchestrator' (Mac) or 'Desktop coordinator' (Desktop).
-- Read only. Agents never write "Quick answer" or "Zaal's answer"; only Zaal does.
-- "Quick answer" column confirmed in the live Agent orders schema on 2026-12-12 (query ran without error).
-- The Desktop's [IMan] lane rows are left out: scripts/iman-lanes.sql lists every one of them (ORD-2180).
SELECT "Order ID", "Order", "Status", "Quick answer", url
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Agent" = ?
  AND "Quick answer" IS NOT NULL
  AND "Quick answer" <> ''
  AND "Status" NOT IN ('Done', 'Archived')
  AND NOT ("Agent" = 'Desktop coordinator'
           AND (COALESCE("Order", '') LIKE '[IMan] OPEN LANE:%' OR COALESCE("Order", '') LIKE '[IMan] CLOSE LANE:%'))
ORDER BY datetime("Created") DESC
LIMIT 20;
