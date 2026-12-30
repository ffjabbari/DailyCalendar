# DailyCalendar

A week view and assistant over Fred's Google Calendar. What he types or says ("book 30 minutes with Alex Tuesday at 10", "move the dentist to
Friday", "when am I free Thursday for an hour?") is done at once in Google Calendar, with Undo for 24 hours. Each event shows its documents
(DailyDocuments) and notes (DailyNotes); Make agenda writes and attaches a Google Doc; meetings found in notes are added; and a briefing reaches
the iPhone 10 minutes before each event. Part of the Daily suite. Private app behind the website's sign-in.

## Run and change it
```
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest                              # unit tests (fake Google Calendar)
cd terraform/dailycalendar && terraform init -backend-config=backend.s3.tfbackend && terraform apply   # work2, profile website-deploy
python3 scripts/publish-web.py --push                   # the page at /docs2/dailycalendar/
```
Run Terraform with `env -u AWS_ACCESS_KEY_ID -u AWS_SECRET_ACCESS_KEY`. The Google connection is DailyDocuments' (one for the suite); the
CloudFront route `/docs2/dailycalendar/api/*` is added by `infra/dailycalendar/cloudfront_api_behavior.py` in the website repo.

## Status
- Version 1a: built and tested (unit tests); live in AWS; reading the calendar waits for the Calendar API to be enabled and Google reconnected.
- Version 1b: Outlook calendar, focus time, time-boxed to-dos. Designed, not built.

## Docs
Design cards in `Docs/` (open `Docs/index.html`): 001 to 006 (idea, use cases, suite, integrations, connectors, comparison), 007 requirements,
008 data model. Public copy: https://ffjconsultingllc.com/daily/. How to use it: Docs2 card 056 (private).
