# Automation

## School assistant (`school/`)

Sends Discord messages about Moodle deadlines, exams and marks. Standard-library Python, Linux only.

- **08:00**: days to each exam, deadlines in the next 14 days
- **21:00**: a reminder if there's an exam tomorrow, late work, deadlines in the next 3 days
- **At login**: a message straight away, even if the 08:00 one was missed
- **As needed**: every new school email, deadline warnings (7, 2 and 1 days before) and new marks, never between midnight and 08:00

```bash
python3 school/school.py setup    # connect accounts and start the timer
python3 school/school.py mail     # connect only the school mail
python3 school/school.py preview  # print the messages without sending them
python3 school/school.py list     # show deadlines
python3 school/school.py done 2   # stop reminders for deadline 2
python3 school/school.py calendar # write exams.ics from exams.json
python3 school/school.py stop     # turn the timer off
python3 school/test_school.py     # run the tests
```

Exams go in `school/exams.json` (copy `school/exams.example.json`), which is not committed.
Work that Moodle shows no deadline for goes in `school/tasks.json` (copy `school/tasks.example.json`), also not committed.

`school/config.json` holds the Moodle and mail servers (set for Sorbonne Université's science faculty).
The pass-mark rules in `school.py` are for two specific courses; other courses only get new-mark alerts.

Keys are kept in the system keyring, never in these files. Needs PyGObject, `xdg-mime` and a
systemd user session. The optional email digest also needs the `claude` command.
