# Drill: version skew

An agent makes textclean keep capitals, so names look nicer. It updates
textclean's test and fixes search, the one caller it noticed. Both pass.

It never touched invoices, which still expects lower case. Without the live
check, textclean ships and the live invoices starts writing "Green TEA x3: 150".
