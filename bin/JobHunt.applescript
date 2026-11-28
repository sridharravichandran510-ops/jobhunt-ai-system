-- Job Hunt launcher (built 28 Nov 2026). Runs the local jh tool; no Claude usage.
set jh to "~/job-hunt"
set choices to {"Daily search (last 1 day)", "Daily search (last 3 days)", "Weekly massive search (takes hours)", "Show latest shortlist", "Show coverage report", "Self-test (check everything works)", "Open job-hunt folder"}
set pick to choose from list choices with title "Job Hunt" with prompt "What do you want to run?" default items {"Daily search (last 1 day)"}
if pick is false then return
set p to item 1 of pick
set q to quoted form of jh
if p starts with "Daily search (last 1" then
	set cmd to "cd " & q & " && bin/jh daily --days 1 && open reports/shortlist_$(date +%F).html"
else if p starts with "Daily search (last 3" then
	set cmd to "cd " & q & " && bin/jh daily --days 3 && open reports/shortlist_$(date +%F).html"
else if p starts with "Weekly" then
	set cmd to "cd " & q & " && caffeinate -i bin/jh weekly && open reports/shortlist_$(date +%F).html reports/coverage_$(date +%F).html"
else if p starts with "Show latest shortlist" then
	do shell script "cd " & q & " && open \"$(ls -t reports/shortlist_*.html | head -1)\""
	return
else if p starts with "Show coverage" then
	do shell script "cd " & q & " && bin/jh report >/dev/null; open \"$(ls -t reports/coverage_*.html | head -1)\""
	return
else if p starts with "Self-test" then
	set cmd to "cd " & q & " && bin/jh selftest"
else
	do shell script "open " & q
	return
end if
tell application "Terminal"
	activate
	do script cmd
end tell
