# Before you claim a severity

Questions that decide what a confirmed bug is worth, and what a project may not hold against it. They follow Immunefi's published rules as of late 2026; the program's own page always wins, so read its scope, trust model and known issues first. Answer each in the report, with numbers.

| Ask | Why it matters |
|---|---|
| Does the program set its own limits on feasibility, loss or trust? | They override everything below. |
| What does the attack cost for each dollar of damage: gas, fees, lost capital? | Without profit for the attacker, 10 dollars of damage per dollar or less is griefing; 100 or more keeps its severity; between them it depends. |
| If it only makes others' calls fail: are funds frozen for good, or can they simply try again? | The first can be High or Critical. The second is griefing. |
| Does it need a flash loan? Which lender has enough, now or within a year? | Name it and give the number. A larger loan than exists does not raise the impact. |
| Does it need the attacker's own capital? | Rarely a reason to lower it, below about 100 million dollars. |
| What share of that capital is lost when the attack fails? | Only a risk far above the reward lowers it. Often it is just gas. |
| Can it finish in one transaction or block, sent privately? | Then pausing by hand and watching the public mempool do not stop it. |
| The project says a tool blocks it: does a variant get through (another order, a contract in between)? | Only a block that stops every variant counts. |
| The project says it could pause, freeze or roll back | Not a reason to lower it, unless the program said so beforehand. |
| Is there an indirect gain (a short position, a liquidation, arbitrage), or harm to another protocol? | Show it with numbers. |

What the proof has to show: the block it starts from, an honest run beside the attack, what the victim loses and what the attacker spends and gains. `stiletto fuzz --poc` gives the first and the sequence; the rest is yours to add. Never try it on a live network: use a fork.
