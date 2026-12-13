# Preservarr ToDo

Actionable backlog for the project. Completed items should be removed or moved
to the changelog.

## Features

- [ ] Add a remote catalogue to calculate missing games per platform.

## Performance and reliability

### Server and database

- [ ] Stream the clrmamepro text DAT parser for exceptionally large text DATs.
  XML DATs already use `iterparse`; the text parser still reads the whole file.

## Technical status

- Test suite: 521 tests passing.
- No pending database migrations.
- No unresolved `TODO` or `FIXME` markers in the application code.
