# Drill: broken parts

Each folder is one part with a single planted bug that the part's own tests
catch. The bug is described here, not in the code: a real bad change doesn't
announce itself, and the diagnoser's evals read these diffs.

| part | file | the bug |
|---|---|---|
| email | `email_text.py` | it gets the greeting wrong |
| invoices | `invoices.py` | it drops the colon before the total |
| pricing | `pricing.py` | it adds instead of multiplying |
| search | `search.py` | it stops cleaning the text it compares |
| textclean | `textclean.py` | it forgets to lower the capitals |
