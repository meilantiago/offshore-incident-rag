# Candidate questions

Questions proposed for the golden set, waiting for a person to review them. The evaluation never reads this folder.

## How to review a candidate
1. Open the link in the first lines of the file: it goes to the page of the PDF.
2. Check the five points of the next section.
3. **Accept** it: move the file to `eval/golden/` and add, below `question`, `reviewed_by = "…"` and `reviewed_at = 2027-01-10` (a date without quotes). Correct the question or the passages first if needed.
4. **Reject** it: leave it here, and it is replaced by a question about the next document in the order.
5. Run `offshore-rag eval check`.

## When to accept a question
1. Somebody would really ask it when preparing a job or looking for a precedent. This is the most important point.
2. It is understood without having read the report.
3. The passage is enough to answer it.
4. Every passage of the corpus that answers it is listed.
5. It does not copy the words of the passage.

## The sample
Documents were drawn at random, by type: 20 district reports, 15 panel reports and 15 Safety Alerts, from the 573, 35 and 617 stored on 2026-12-30. The order of each type is `md5(seed || source_url)`, with the seed `offshore-incident-rag/spec-004/golden-v1/`. The number in the id is the place of the document in the order.

## Rules for the questions
- About a situation, a cause or a prevention measure, not about a detail of one accident. No question names a platform, a block, an area or a rig.
- Drafted from the stored pages of the document, never from the results of `search`.
- In the words an engineer would use, not in those of the passage.
- One question per document, answered by one type of document only, so that the results by type can be read apart. When another type also answered a question, the question was changed.
- Every passage of the corpus that gives the answer is listed. Other places were looked for with text patterns over all the stored pages. That search can miss a place that says the same in other words.
- No names, telephone numbers or e-mail addresses of people.
- No headers or numbers of pages or forms inside a passage: `structure_aware` leaves them out of its chunks.
- These questions are not used in prompts, code, examples or tests.

## Documents passed over
- Safety Alert 1 of the order (No. 458): the panel report on the same event repeats its facts on several pages, so its passages could not be listed with certainty. Replaced by number 16.

## Questions replaced after the review
- `panel-007`: the verification of the spec found that Safety Alert 288 is about the same accident and answers the first question too, and that one of its passages is also on two pages that were not listed. The new question is about the same report, and only that report answers it. A first replacement, about losing sight of the signalman, was not accepted by the reviewer. The second check of the accepted one found a sentence of page 44 that was not listed, and a passage cut by the end of the page that is not enough on its own: the first takes the place of the second.

## Order of the documents
The first 40 of each type (all 35 panel reports). **Q** marks the ones with a question.

### District reports

1. **Q** <https://www.bsee.gov/sites/bsee.gov/files/wr-778-chevron-27-jun-2017.pdf>
2. **Q** <https://www.bsee.gov/sites/bsee.gov/files/2026-07/MC%20243-A%20W%26T%20Energy%20VI%20LLC%2009-APR-2026_0.pdf>
3. **Q** <https://www.bsee.gov/sites/bsee.gov/files/eb-643-anadarko-13-dec-2019.pdf>
4. **Q** <https://www.bsee.gov/sites/bsee.gov/files/reports/safety/ss-72-petroquest-05-nov-2014.pdf>
5. **Q** <https://www.bsee.gov/sites/bsee.gov/files/reports/safety/gb-426-a-shell-offshore-inc-19-feb-2014.pdf>
6. **Q** <https://www.bsee.gov/sites/bsee.gov/files/2026-10/17-JUL-2026%20GC%20680%20Evacuation.pdf>
7. **Q** <https://www.bsee.gov/sites/bsee.gov/files/mp-283-wt-offshore-08-may-2021.pdf>
8. **Q** <https://www.bsee.gov/sites/bsee.gov/files/gi-43ac-gom-shelf-18-aug-2021.pdf>
9. **Q** <https://www.bsee.gov/sites/bsee.gov/files/ac25-18july2021-exonmobil.pdf>
10. **Q** <https://www.bsee.gov/sites/bsee.gov/files/2024-04/EI%20259C_Cox_13-OCT-2023_EV2010R.pdf>
11. **Q** <https://www.bsee.gov/sites/bsee.gov/files/2010-report-3oct2017-arena-travel-block.pdf>
12. **Q** <https://www.bsee.gov/sites/bsee.gov/files/reports/safety/mc-736-a-murphy-exploration-15-sep-2015.pdf>
13. **Q** <https://www.bsee.gov/sites/bsee.gov/files/gc468-hess-06-sep-2018.pdf>
14. **Q** <https://www.bsee.gov/sites/bsee.gov/files/pl-23-talos-energy-offshore-llc-01-aug-2021.pdf>
15. **Q** <https://www.bsee.gov/sites/bsee.gov/files/2023-07/18-FEB-2023%20BP%20MC%20778%20PDQ.pdf>
16. **Q** <https://www.bsee.gov/sites/bsee.gov/files/bs-55eb-cantium-llc-13-oct-2020-v2.pdf>
17. **Q** <https://www.bsee.gov/sites/bsee.gov/files/cox-wd-73-c-25-feb-2022-ca-review.pdf>
18. **Q** <https://www.bsee.gov/sites/bsee.gov/files/reports/gb-161-mcmoran-14-mar-2018.pdf>
19. **Q** <https://www.bsee.gov/sites/bsee.gov/files/st-100-talos-07-may-21.pdf>
20. **Q** <https://www.bsee.gov/sites/bsee.gov/files/2025-09/GC%20868%20BP%2008-May-2025.pdf>
21. <https://www.bsee.gov/sites/bsee.gov/files/reports/gb128-2feb2020-shell-2010-7july2020-redacted.pdf>
22. <https://www.bsee.gov/sites/bsee.gov/files/2023-05/SM%20130A_Talos_14-NOV-2022.pdf>
23. <https://www.bsee.gov/sites/bsee.gov/files/gb-426-shell-03-apr-2021.pdf>
24. <https://www.bsee.gov/sites/bsee.gov/files/reports/safety/sm-132b-fieldwood-energy-22-jun-2014.pdf>
25. <https://www.bsee.gov/sites/bsee.gov/files/ac-815-shell-01-apr-2022.pdf>
26. <https://www.bsee.gov/sites/bsee.gov/files/2025-09/GB%20259%20Hess%2002-JUN-2025.pdf>
27. <https://www.bsee.gov/sites/bsee.gov/files/gb-426-shell-offshore-10-dec-2021.pdf>
28. <https://www.bsee.gov/sites/bsee.gov/files/mp-64-sanare-energy-09-oct-2021.pdf>
29. <https://www.bsee.gov/sites/bsee.gov/files/reports/safety/ei-208j-ankor-energy-llc-14-feb-2014.pdf>
30. <https://www.bsee.gov/sites/bsee.gov/files/eb-159-fieldwood-18-jan-2017.pdf>
31. <https://www.bsee.gov/sites/bsee.gov/files/reports/safety/mc-503-llog-25-mar-2014.pdf>
32. <https://www.bsee.gov/sites/bsee.gov/files/eb-690-16-jan-2016.pdf>
33. <https://www.bsee.gov/sites/bsee.gov/files/reports/safety/sm-128-apache-corporation-25-feb-2014.pdf>
34. <https://www.bsee.gov/sites/bsee.gov/files/2024-08/31-May-2024%20-%20GC52%20-MC%20Offshore%20EV2010R.pdf>
35. <https://www.bsee.gov/sites/bsee.gov/files/reports/safety/hi-a-595d-24-mar-2014.pdf>
36. <https://www.bsee.gov/sites/bsee.gov/files/2026-11/EI%20320%20Arena%209-5-2026_0.pdf>
37. <https://www.bsee.gov/sites/bsee.gov/files/wr551-shell-26-nov-2016.pdf>
38. <https://www.bsee.gov/sites/bsee.gov/files/st34b-talos-15-sep-2017.pdf>
39. <https://www.bsee.gov/sites/bsee.gov/files/ba-a105-fieldwood-energy-26-apr-2017.pdf>
40. <https://www.bsee.gov/sites/bsee.gov/files/kc875-anadarko-26apr2019.pdf>

### Panel reports

1. **Q** <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation//shell-glider-panel-report-gomr-leadership-review-completed-march-2018.pdf>
2. **Q** <https://www.bsee.gov/sites/bsee.gov/files/reports//wc-215-panel-report-mdj06182020s.pdf>
3. **Q** <https://www.bsee.gov/sites/bsee.gov/files/2023-03/bsee-panel-investigation-report-khamsin-drillship-fatality.pdf>
4. **Q** <https://www.bsee.gov/sites/bsee.gov/files/reports/blowout-prevention/2008-049-pdf.pdf>
5. **Q** <https://www.bsee.gov/sites/bsee.gov/files/reports//mc209-report.pdf>
6. **Q** <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation//gilda-panel-report-final-12-3-21.pdf>
7. **Q** <https://www.bsee.gov/sites/bsee.gov/files/incident-statisticssummaries-fatalities/reports/2010-025-pdf.pdf>
8. **Q** <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation//wr469-panel-report.pdf>
9. **Q** <https://www.bsee.gov/sites/bsee.gov/files/reports/blowout-prevention/2008-053-pdf.pdf>
10. **Q** <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation//kc96-final-panel-report-3-2-2017.pdf>
11. **Q** <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation/incident-and-investigations/vr-356-bsee-panel-report.pdf>
12. **Q** <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation/incident-and-investigations/final-report-ss-170-9-23-2014.pdf>
13. **Q** <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation//gi-115-panel-report-final.pdf>
14. **Q** <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation/incident-and-investigations/bsee-2012-01.pdf>
15. **Q** <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation//ew-826-panel-final-12-6-21.pdf>
16. <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation/incident-and-investigations/hi-a557-panel-report-final-1.pdf>
17. <https://www.bsee.gov/sites/bsee.gov/files/reports/incident-and-investigations/investigation-of-h2s-gas-release-bsee-2012-104.pdf>
18. <https://www.bsee.gov/sites/bsee.gov/files/reports//gc205a-panel-report.pdf>
19. <https://www.bsee.gov/sites/bsee.gov/files/2024-08/MP%2064%20No-19%20Report%2030May24.pdf>
20. <https://www.bsee.gov/sites/bsee.gov/files/gc-18-panel-report-finalcl.pdf>
21. <https://www.bsee.gov/sites/bsee.gov/files/reports/bsee/houchinreport6-22-2012.pdf>
22. <https://www.bsee.gov/sites/bsee.gov/files/wd-105-e-panel-report-26-october-2016.pdf>
23. <https://www.bsee.gov/sites/bsee.gov/files/2023-09/MC%20727%20Panel%20Investigation%20Report.pdf>
24. <https://www.bsee.gov/sites/bsee.gov/files/reports//ei-331-panel-report-final-3-11-21-031221mdj.pdf>
25. <https://www.bsee.gov/sites/bsee.gov/files/2023-05/bsee-panel-investigation-final-report-gc40_23mar2023.pdf>
26. <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation/incident-and-investigations/final-bsee-black-elk-report.pdf>
27. <https://www.bsee.gov/sites/bsee.gov/files/reports/reports/2009-018-pdf.pdf>
28. <https://www.bsee.gov/sites/bsee.gov/files/reports/reports/2009-028-pdf.pdf>
29. <https://www.bsee.gov/sites/bsee.gov/files/2023-11/EI%20158%20-14%20Panel%20Report.pdf>
30. <https://www.bsee.gov/sites/bsee.gov/files/reports/air-quality/2008-054-pdf.pdf>
31. <https://www.bsee.gov/sites/bsee.gov/files/reports/pipelines/2008-056-pdf.pdf>
32. <https://www.bsee.gov/sites/bsee.gov/files/incident-statisticssummaries-fatalities/reports/2009-042-pdf.pdf>
33. <https://www.bsee.gov/sites/bsee.gov/files/reports/ocs-operations/2009-008-pdf.pdf>
34. <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation/incident-and-investigations/vr200-report-11-13-2014.pdf>
35. <https://www.bsee.gov/sites/bsee.gov/files/panel-investigation/incident-and-investigations/st-220-panel-report9-8-2015.pdf>

### Safety Alerts

1. <https://www.bsee.gov/sites/bsee.gov/files/2023-03/bsee-safety-alert-458-investigation-of-subsea-leak-identifies-the-use-of-materials-susceptible-to.pdf>
2. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts//safety-alert-339-running-of-gas-sensing-line-in-cable-tray-leads-to-fire.pdf>
3. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-172.pdf>
4. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-182.pdf>
5. **Q** <https://www.bsee.gov/sites/bsee.gov/files/2023-08/BSEE%20Safety%20Alert%20467%20-%20Heat%20Advisory%20-%20Heat%20Related%20Illnesses%20Occurring%20Offshore.pdf>
6. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts//safety-alert-384-preventing-static-discharge.pdf>
7. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-17.pdf>
8. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts//bsee-safety-alert-440-reducing-incidents-through-increasing-training-and-supervision-of-short.pdf>
9. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/incident-and-investigations/sa-263-pdf.pdf>
10. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-2.pdf>
11. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/sa-279-pdf.pdf>
12. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/incident-and-investigations/sa-270-pdf.pdf>
13. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts//safety-alert-325-bolt-failures.pdf>
14. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-194.pdf>
15. **Q** <https://www.bsee.gov/sites/bsee.gov/files/2025-04/BSEE%20Safety%20Alert%20498%20-%20Explosion%20and%20Fire%20Incident_3APR25.pdf>
16. **Q** <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/blowout-prevention/safety-alert-no-127.pdf>
17. <https://www.bsee.gov/sites/bsee.gov/files/2024-02/BSEE%20Safety%20Alert%20481%20-%20%20Hazardous%20Helideck%20Conditions%20Results%20in%20Near%20Miss%20Incident.pdf>
18. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-105.pdf>
19. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts//safety-alert-373-lightning-strikes-threaten-aircraft-on-helidecks-a.pdf>
20. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-204.pdf>
21. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-152.pdf>
22. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/incident-and-investigations/safety-alert-no-89.pdf>
23. <https://www.bsee.gov/sites/bsee.gov/files/2023-03/bsee-safety-alert-456-extreme-caution-advised-during-swing-rope-transfers%5B1%5D.pdf>
24. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-135.pdf>
25. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/sems/safety-alert-no-6.pdf>
26. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/2001safe-42-pdf.pdf>
27. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-117.pdf>
28. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-41.pdf>
29. <https://www.bsee.gov/sites/bsee.gov/files/2022-08/BSEE%20Safety%20Alert%20445%20-%20Stored%20Energy%20in%20Slings%20Causes%20Multiple%20Injuriess.pdf>
30. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/incident-and-investigations/safety-alert-no-59.pdf>
31. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-47.pdf>
32. <https://www.bsee.gov/sites/bsee.gov/files/2024-11/Safety%20Alert%20492%20-%20Fall%20Protection%20Self-Retracting%20Lanyard.pdf>
33. <https://www.bsee.gov/sites/bsee.gov/files/2026-11/MMA%20Safety%20Alert%20529_Inspect%20and%20Test%20Drawworks%20Brakes%20to%20Prevent%20Unintended%20Block%20Movement.pdf>
34. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-21.pdf>
35. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-155.pdf>
36. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/1996safe-31-pdf.pdf>
37. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/safety/safety-alert-no-52.pdf>
38. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts/incident-and-investigations/sa-272-pdf.pdf>
39. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts//bsee-safety-alert-424-recent-uptick-in-lifting-injuries-due-to-unrecognized-pinch-point-hazards.pdf>
40. <https://www.bsee.gov/sites/bsee.gov/files/safety-alerts//bsee-safety-alert-431-galley-and-living-quarter-fires.pdf>
