# ExamGuard

## Run locally with MySQL

The app uses the `newsirdom` database and the `exgrd` table shown in the
project's database screenshot. The table must contain:

- `userid`: auto-incrementing primary key
- `player`: `VARCHAR(255)` username
- `password`: `VARCHAR(255)` password hash

New passwords are stored as salted PBKDF2 hashes, not as plain text. The
existing `password` column can hold these hashes. Existing plain-text password
rows will not authenticate; reset those accounts or migrate them to hashes
before using them.

To prevent duplicate usernames even if two registrations happen at once, check
for existing duplicates in phpMyAdmin:

```sql
SELECT player, COUNT(*) AS name_count
FROM exgrd
GROUP BY player
HAVING COUNT(*) > 1;
```

If that query returns no rows, add a unique key:

```sql
ALTER TABLE exgrd ADD UNIQUE KEY uq_exgrd_player (player);
```

Install the MySQL driver:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The default connection settings have been verified against the local database:
host `127.0.0.1`, port `3306`, database `newsirdom`, username `root`, and an
empty password. If your MySQL account uses different credentials, override them
in PowerShell before starting the app:

```powershell
$env:EXAMGUARD_DB_USER = "your_mysql_username"
$env:EXAMGUARD_DB_PASSWORD = "your_mysql_password"
```

Override the host, port, and database with `EXAMGUARD_DB_HOST`,
`EXAMGUARD_DB_PORT`, or `EXAMGUARD_DB_NAME` if your MySQL setup differs. For
security, create a separate MySQL user limited to `newsirdom.exgrd` instead of
using `root` when deploying beyond a local development machine.

Start the website:

```powershell
.\.venv\Scripts\python.exe main.py
```

The app opens `http://127.0.0.1:8000` in your browser. Keep the server running
while using it; press Ctrl+C in the terminal to stop it.

On the saved quizzes page, open a quiz and select **Generate quiz link**. This
creates a URL that opens the questions-only PDF in a browser, with a button to
copy the URL. By default the link uses this computer's local ExamGuard address
and works only while the app is running on this computer.

To make the URL usable by other people, the app must be hosted on an internet-
reachable server with its database available. Configure the public base URL
before starting ExamGuard:

```powershell
$env:EXAMGUARD_PUBLIC_URL = "https://your-public-host.example"
.\.venv\Scripts\python.exe main.py
```

The domain must point to the server running ExamGuard, and HTTPS/reverse proxy
configuration must forward `/quiz-pdf/<quiz-id>` requests to the app.
