# Xen run report: run-32c1e3c101

**Task.** Write a Python CLI that searches data.csv by keyword, add a test, run it and fix any failure.

**Status.** finished · **Model.** stub/stub-policy-v1 · **Turns.** 7 · **Time.** 140 ms · **Tokens.** 0 in / 0 out

## Summary

Built search.py over data.csv. It failed on a case-sensitive CSV key, the key was fixed, the CLI now returns ranked hits, and test_search.py passes.

## Files changed (3)

### `data.csv` (created)

```diff
--- a/data.csv
+++ b/data.csv
@@ -0,0 +1,6 @@
+id,url,title,text
+1,https://example.com/roblox-1,Roblox scripting basics,learn luau roblox script basics
+2,https://example.com/roblox-2,Luau obfuscation notes,roblox obfuscator luau vm
+3,https://example.com/python-1,Python for beginners,python lists loops functions
+4,https://example.com/roblox-3,Roblox remote events,roblox script remote events client
+5,https://example.com/git-1,Git undo guide,git reset revert commit
```

### `search.py` (created, then edited)

```diff
--- a/search.py
+++ b/search.py
@@ -15,7 +15,7 @@
     words = [w for w in query.lower().split() if w]
     scored = []
     for row in rows:
-        text = (row["Title"] + " " + row["text"]).lower()
+        text = (row["title"] + " " + row["text"]).lower()
         score = sum(text.count(word) for word in words)
         if score:
             scored.append((score, row))
```

### `test_search.py` (created)

```diff
--- a/test_search.py
+++ b/test_search.py
@@ -0,0 +1,15 @@
+"""Self-check for search.py."""
+import search
+
+rows = search.load()
+assert rows, "no rows loaded"
+
+hits = search.search("roblox script", rows)
+assert hits, "expected at least one hit for 'roblox script'"
+assert hits[0][0] >= 1, "top score should be positive"
+assert hits[0][1]["url"].startswith("http"), "url should be a link"
+
+empty = search.search("zzzzzz", rows)
+assert empty == [], "unexpected matches for nonsense query"
+
+print(f"ok: {len(rows)} rows, {len(hits)} hits, top={hits[0][1]['title']}")
```

## Commands run (3)

| # | command | exit | time |
| --- | --- | --- | --- |
| 1 | `python3 search.py --query 'roblox script'` | 1 | 80 ms |
| 2 | `python3 search.py --query 'roblox script'` | 0 | 26 ms |
| 3 | `python3 test_search.py` | 0 | 19 ms |

### Output of failed commands

`python3 search.py --query 'roblox script'`

```
Traceback (most recent call last):
  File "/tmp/xen-ws/search.py", line 41, in <module>
    sys.exit(main())
  File "/tmp/xen-ws/search.py", line 31, in main
    results = search(args.query, load())
  File "/tmp/xen-ws/search.py", line 18, in search
    text = (row["Title"] + " " + row["text"]).lower()
KeyError: 'Title'
```

## Verification

- `python3 test_search.py`

## Skills used

- python
- debugging

## Open issues

- None. Every command in this run ended at exit 0.

## Timeline

1. **thought** · Plan: (1) load the Python and debugging skills, (2) write the data and the search CLI, (3) run it, (4) fix whatever breaks, (5) add a test and run it, (6) repor
2. **load_skill** · `{"names": ["python", "debugging"]}`
3. **thought** · Writing the sample corpus first so the CLI has something real to search.
4. **write_file** · `{"path": "data.csv", "content": "id,url,title,text\n1,https://example.com/roblox-1,Roblox scripting basics,learn luau roblox script basics\n2,https://example.co`
5. **thought** · Now the CLI itself.
6. **write_file** · `{"path": "search.py", "content": "\"\"\"Tiny search over scraped pages. Usage: python3 search.py --query roblox\"\"\"\nimport argparse\nimport csv\nimport sys\n`
7. **thought** · Running it to see whether it actually works.
8. **run_shell** · `{"command": "python3 search.py --query 'roblox script'"}`
9. **thought** · It failed on a real bug: the CSV header is lowercase `title`, the code reads `Title`. Fixing the key rather than the data.
10. **edit_file** · `{"path": "search.py", "old_text": "row[\"Title\"]", "new_text": "row[\"title\"]"}`
11. **thought** · Re-running the same command to confirm the fix.
12. **run_shell** · `{"command": "python3 search.py --query 'roblox script'"}`
13. **thought** · It works. Adding a test so the next change is checked, not guessed.
14. **write_file** · `{"path": "test_search.py", "content": "\"\"\"Self-check for search.py.\"\"\"\nimport search\n\nrows = search.load()\nassert rows, \"no rows loaded\"\n\nhits = s`
15. **run_shell** · `{"command": "python3 test_search.py"}`
16. **finish** · `{"summary": "Built search.py over data.csv. It failed on a case-sensitive CSV key, the key was fixed, the CLI now returns ranked hits, and test_search.py passes`
