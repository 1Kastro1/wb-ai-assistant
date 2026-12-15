# Read efficiency follow-up (pending acceptance)

Keep exact review/question filtering, account isolation and all publication
checks. Existing review facet reads now share a short 15-second cache;
question counts share a 10-second cache on PostgreSQL. SQLite reads remain
immediate. The question intent classifier is unchanged. For intent pages read
only ID and text in bounded batches, count exact matches, then retrieve full
records only for the requested page. Question statistics read three columns
instead of all ORM rows. Latest automation job lookups use LIMIT 1.

Routine notification reads outside the notification section omit the archived
history, not active incidents or unread counts. Opening the section still
loads the history and acknowledges through the existing explicit endpoint.
Registration polling uses the existing nonoverlapping poller. Automatic
backlogs no longer cause three-second job polling; explicit user operations
retain fast polling and their existing direct progress checks. Ordinary job
polls run every 30 seconds; preview notifications every 45 seconds. Hidden tabs
pause their network reads; failed polling backs off. Settings pages without
job displays do not poll jobs. Heavy independent feature panels are split
with the existing Next dynamic import mechanism.

No index migration, model setting, worker concurrency, publication or quality
change. Validate actual build sizes, filter response time, navigation and
worker CPU on the VPS before drawing conclusions. Indexes should be selected
from representative EXPLAIN plans, not guessed from row counts.
