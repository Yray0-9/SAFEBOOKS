SafeBooks – Minutes of Panel Recommendations

Panel    Comments/Suggestion               Action Taken

Arkie    Fix outdated login alerts and     Updated login feedback to replace
         allow rejected bookkeepers to     previous alerts. Rejected applicants
         resubmit proof.                   can view the rejection reason and
                                           resubmit proof for admin review.
                                           Successful resubmission returns
                                           the account to Pending Approval.

Velly    Separate location into province,  Replaced cascading dropdowns with a searchable
         city/municipality, and barangay   Davao Region location selector in Add and Edit
         during client registration.       Client. Results display the available province,
                                           city/municipality, and barangay hierarchy. The
                                           selected location is saved as one formatted
                                           value, reducing manual selections.

Velly    Add reminder notifications for    Implemented financial record reminders in the
         bookkeepers about upcoming        Bookkeeper notification bell, with advance and
         monthly, quarterly, and annual    expected-date alerts based on saved schedules.
         client transaction records.       Bookkeepers can adjust the lead time in
                                           Settings. Automated checks prevent duplicate
                                           reminders and skip completed periods.

Arkie    Allow mobile applicants to take   Added live camera capture beside Choose File on
         photos of verification documents  the Pending Approval page for supported mobile
         during registration.              and desktop browsers. Applicants can capture,
                                           preview, retake, or clear a photo before using
                                           the existing proof submission process.
                                           Verified capture and proof resubmission.

Arkie    Add a data privacy statement      Added the draft Privacy Notice and contextual
         before collecting personal       acknowledgement and consent controls in the
         information and verification     registration and verification pages. The server
         documents.                        validates the accepted notice version and saves
                                           timestamps for registration and proof submission,
                                           preserving existing accounts. Verified account
                                           registration and proof consent through browser
                                           and server tests. The notice remains a draft
                                           pending final policy confirmation.

Arkie    Show the client's profit or       Replaced combined transaction totals in the
         loss for each period in the       Financial Records and Dashboard displays with
         financial records and email       recorded profit or loss. The calculation deducts
         notifications.                    recorded Expenses from Sales for matching periods.
                                           Client emails show the covered period, financial
                                           result, and newly recorded transaction details.
                                           Tax amounts remain separate, and incomplete
                                           records are clearly identified. Verified the
                                           calculation, worksheet, and email workflow.
