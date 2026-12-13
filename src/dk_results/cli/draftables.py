import logging

from dk_results.draftkings.session import AuthSession
from dk_results.logging import configure_logging

# load the logging configuration
configure_logging()
logger = logging.getLogger(__name__)


auth_session = AuthSession(export_on_miss=True)
session = auth_session.get_session()

dk_id = 181453948
dg = 133307

# response = requests.get(
#     f"https://api.draftkings.com/draftgroups/v1/draftgroups/{dg}/draftables/"
# )

# js = response.json()

# draftables = js["draftables"]
# competitions = js["competitions"]
# draftStats = js["draftStats"]
# playerGameAttributes = js["playerGameAttributes"]

# draftable = draftables[0]

leaderboard_response = session.get(
    f"https://api.draftkings.com/scores/v1/leaderboards/{dk_id}?format=json&embed=leaderboard"
)

js_leaderboard = leaderboard_response.json()

vips = [
    "aplewandowski",
    "FlyntCoal",
    "Cubbiesftw23",
    "Mcoleman1902",
    "cglenn91",
    "tuck8989",
    "Notorious",
    "Bra3105",
    "ChipotleAddict",
    "papagates",
    "EmpireMaker2",
    "AdamLevitan",
]

found_users = [user for user in js_leaderboard["leaderBoard"] if user["userName"] in vips]

for user in found_users:
    print(user["userName"])
    entryKey = user["entryKey"]
    scorecard_response = session.get(
        f"https://api.draftkings.com/scores/v2/entries/{dg}/{entryKey}?format=json&embed=roster"
    )
    scorecard_js = scorecard_response.json()

    roster = scorecard_js["entries"][0]["roster"]

    for scorecard in roster["scorecards"]:
        firstName = scorecard.get("firstName")
        lastName = scorecard.get("lastName")
        displayName = scorecard.get("displayName")
        rosterPosition = scorecard.get("rosterPosition")
        score = scorecard.get("score")
        stats = scorecard.get("stats")
        statsDescription = scorecard.get("statsDescription")
        timeremaining = scorecard.get("timeRemaining")

        projection = scorecard.get("projection")

        valueIcon = projection.get("valueIcon")

        print("scorecard properties:")
        print("  firstName:", firstName)
        print("  lastName:", lastName)
        print("  displayName:", displayName)
        print("  rosterPosition:", rosterPosition)
        print("  score:", score)
        print("  stats:", stats)
        print("  statsDescription:", statsDescription)
        print("  timeRemaining:", timeremaining)
