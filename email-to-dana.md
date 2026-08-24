**Subject: Meridian positions feed — validation findings and next steps**

Hi Dana,

Thanks for sending the sample positions feed and the accompanying field-mapping notes. I’ve completed an initial validation pass and wanted to summarize the findings and confirm a few items before we move to the full production-sized file.

**Blocking — need your team to confirm or correct these:**

1. **Two "Closed" positions with nonzero NAV** (`src-1015`, `src-1017`) —
   your notes say Closed should mean NAV 0, so I've held these out rather
   than guess which number is right.
2. **`src-1007` appears twice in the same file** with two different NAVs.
   For corrections delivered in later files we'll follow your "latest file
   wins" rule — that's already built in. But within a single file there's
   no ordering signal to trust: should duplicate IDs in the same file
   always be treated as an export error, or is row order meaningful on
   your side?
3. **One negative NAV** (`src-1011`, -$42,100) and **one row missing
   `source_row_id` entirely** — both held out rather than guessed.
4. **One blank `currency`** (`src-1019`). You mentioned positions are
   "almost always USD," but this file also has a genuine EUR row, so I
   didn't want to assume — can you confirm what this one should be?

**Handled on our side:** the one `N/A` commitment (`src-1010`) was mapped
to 0 per your note; we also normalized date formats, currency casing, and
stray whitespace automatically — no action needed there.

**On your share-class question:** our preference is to receive `fund_name`
and `share_class` as separate fields. We can support the appended format
during onboarding, but a separate field avoids relying on fund-name parsing and provides a more stable mapping over time.

**One more to confirm:** you mentioned five funds in this batch; I see six
distinct fund names among accepted rows, and "North Haven VI" also appears
on two of the rejected rows alongside "North Haven VII." Could you confirm
the expected fund universe for this feed?

Once these are sorted, we're ready for the full ~100k-row batch — happy to
do a dry run on a larger sample first if useful. Full validation report
(JSON + text) attached.

Best,
Mohamed
