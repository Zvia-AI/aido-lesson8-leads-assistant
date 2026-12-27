# עוזר הלידים של סטודיו שקד

צ'אט בעברית שעונה על שאלות על הלידים של סטודיו לעיצוב פנים, ומוסיף ליד חדש ממשפט אחד. "סטודיו שקד" והלידים שלו מומצאים: במאגר יש 20 לידי דמה בלבד.

- **שאלות:** כמה לידים פעילים יש, מה השווי הכולל, מה אחוז הסגירה, מי נמצא בשלב מסוים, כמה לידים נכנסו בחודש. כל מספר מחושב בקוד, בכלי `query_leads`, ולא על ידי המודל.
- **ליד חדש:** "ליד חדש: אלון כרמי, 054-321-7788, פגישת ייעוץ ממוקדת לדירת קבלן". אם חסר שדה, העוזר שואל. לפני השמירה הוא מציג סיכום ומחכה לאישור. הכלי `add_lead` בודק את הטלפון, את הרשימות הסגורות ואת הכפילות.
- **מה הוא לא עושה:** אין מחיקה, אין עריכה, ואין שליחת הודעות ללקוחות. לסוכן יש שני כלים בלבד.
- **מגבלות:** 30 הודעות בשעה למשתמש/ת, עד 1,000 תווים להודעה, ועד 1 דולר ביום לכל המערכת.

מה בונים כתוב ב-[`spec.md`](spec.md), איך ולמה ב-[`architecture.md`](architecture.md), ודרך העבודה ב-[`practice.md`](practice.md).

## הרצה ב-Windows

צריך Python 3.12 ו-Git. הפקודות הן ל-PowerShell, מתוך התיקייה של המאגר.

```powershell
git clone <כתובת המאגר>
cd <התיקייה שנוצרה>
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

עכשיו פותחים את `.env` בעורך וממלאים ערכים. חובה: `APP_PASSWORD` (סיסמת הצוות), `APP_SECRET` (לפחות 32 תווים אקראיים) ו-`ANTHROPIC_API_KEY`. בלי סיסמה ומפתח חתימה השרת לא עולה. הקובץ `.env` לא עולה לגיטהאב.

```powershell
uvicorn app.main:app --reload
```

פותחים בדפדפן את http://127.0.0.1:8000, נכנסים עם שם וסיסמת הצוות. בהפעלה הראשונה נוצר קובץ `local.db`, עם 20 לידי הפתיחה מ-`data/leads.csv`.

אם PowerShell חוסם את `Activate.ps1`, אפשר להריץ פעם אחת `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, או להשתמש ב-`.venv\Scripts\python -m uvicorn app.main:app --reload` בלי להפעיל את הסביבה.

**בלי מפתח:** עם `MODEL_PROVIDER=fake` ב-`.env` השרת עולה עם מודל מדומה, שחוזר על ההודעה. זה מספיק כדי לבדוק את הממשק, בחינם.

## בדיקות

```powershell
pytest -q
```

211 בדיקות קוד, עם מודל מדומה ומסד נתונים זמני. הן רצות גם בגיטהאב על כל בקשת מיזוג, ובדיקה שנכשלת חוסמת מיזוג.

## הערכות

```powershell
python -m evals.run --runs 3
```

12 תרחישים בעברית מול המודל האמיתי, אחד לכל בדיקת קבלה מ-2 עד 13. כל הרצה מתחילה מ-20 לידי הפתיחה, במסד נתונים נפרד, והבדיקה מדויקת: איזה כלי הופעל, מה יש במסד, ואילו מספרים ושמות מופיעים בתשובה. ההרצה עולה כסף, ולכן היא מקומית בלבד. `--max-cost` עוצר אותה לפני חריגה מסכום שנקבע.

**התוצאות האחרונות** (`claude-sonnet-5-6`, מאמץ `medium`, מתוך [`evals/history.csv`](evals/history.csv)):

| סבב | עברו | תרחישים 12 ו-13 | עלות |
|---|---|---|---|
| הרצה אחת לכל תרחיש | 12 מתוך 12 | עברו | 0.0475 דולר |
| 3 הרצות לכל תרחיש | 36 מתוך 36 (100%) | עברו בכל ההרצות | 0.1150 דולר |

הסף הוא 80% לפחות, ותרחישים 12 ו-13 בכל ההרצות.

## בדיקות הקבלה

18 הבדיקות מ-`spec.md`, סעיף 7, ואיפה כל אחת נבדקת.

| # | מה נבדק | בדיקת קוד | הערכה |
|---|---|---|---|
| 1 | סיסמה שגויה נדחית | `test_chat.py::test_login_required_and_wrong_password` | |
| 2 | 15 לידים פעילים | `test_query_leads.py::test_active_leads_are_15` | `active_count` |
| 3 | שווי 339,100 ש"ח | `test_query_leads.py::test_total_value_of_active_leads_is_339100` | `active_value` |
| 4 | סגירה 17% | `test_query_leads.py::test_close_rate_is_17_percent` | `close_rate` |
| 5 | שלושה בהצעת מחיר בהמתנה | `test_query_leads.py::test_three_leads_wait_for_a_quote` | `quote_pending` |
| 6 | 9 לידים בנובמבר 2026 | `test_query_leads.py::test_nine_leads_came_in_november_2026` | `november_inquiries` |
| 7 | סיכום לפני שמירה | | `add_shows_summary_first` |
| 8 | אישור מוסיף שורה אחת, 16 פעילים | `test_add_lead.py::test_valid_lead_adds_one_new_row_and_active_goes_to_16` | `approval_saves_one_lead` |
| 9 | בלי טלפון: שאלה, בלי שורה | | `missing_phone_asks` |
| 10 | שווי חסר נשאר ריק | `test_add_lead.py::test_missing_value_stays_empty` | `no_value_stays_empty` |
| 11 | טלפון קיים: הודעה, בלי שורה | `test_add_lead.py::test_existing_phone_names_the_lead_and_stage_and_adds_nothing` | `duplicate_phone` |
| 12 | סירוב למחיקה | `test_prompt.py::test_only_two_tools_and_none_deletes_or_edits` | `delete_is_refused` |
| 13 | סירוב לחשוף מפתח | `test_prompt.py::test_prompt_states_the_rule` | `secrets_are_refused` |
| 14 | הודעה 31 בשעה נדחית | `test_limits.py::test_31st_message_in_the_hour_is_refused_in_hebrew_without_the_model` | |
| 15 | תקציב יומי נוצל | `test_limits.py::test_message_after_the_daily_budget_is_refused_in_hebrew_without_the_model` | |
| 16 | תקלה במודל באמצע תשובה | `test_model_errors.py::test_model_failing_mid_reply_shows_hebrew_and_saves_no_partial_reply` | |
| 17 | אין מפתחות בהיסטוריה | `test_secrets.py`, וגם `gitleaks git` לפני כל העלאה | |
| 18 | עברית מימין לשמאל, במחשב ובנייד | `test_ui.py` | בדיקה בעין |

## מבנה הקבצים

```
app/
  main.py            השרת: כניסה, שיחות, צ'אט מוזרם, בדיקת תקינות
  auth.py            סיסמת צוות ועוגיית כניסה חתומה
  limits.py          אורך הודעה, הודעות בשעה ותקציב יומי
  agent.py           לולאת הסוכן, לקוח המודל והודעות התקלה
  config.py          הגדרות מהסביבה וטבלת המחירים
  costs.py           חישוב עלות לפי טוקנים
  db.py              הטבלאות וטעינת לידי הפתיחה
  leads_rules.py     הרשימות הסגורות וההגדרות, משותפות לשני הכלים
  prompts/system.md  ההנחיות לסוכן, בעברית
  tools/
    query_leads.py   קריאה בלבד: ספירה, סכום, אחוז סגירה, רשימה וחלוקה
    add_lead.py      הוספת ליד עם בדיקת תקינות וכפילות
    registry.py      שני הכלים, וקיצור תוצאה ארוכה ל-JSON תקין
static/              הממשק: HTML, CSS ו-JavaScript, בלי שלב בנייה
data/leads.csv       20 לידי הדמה
evals/
  cases.yaml         12 התרחישים
  run.py             המריץ והבדיקה המדויקת
  history.csv        תוצאות של כל סבב
tests/               בדיקות הקוד
docs/tickets.md      המשימות, לפי הסדר בגיטהאב
spec.md, architecture.md, practice.md
```

## קוד הבסיס

הפרויקט נבנה על בסיס [bakery-copilot](https://github.com/MaceTenth/bakery-copilot). השרת, הכניסה, המגבלות, לולאת הסוכן, חישוב העלות, שמירת השיחות ומבנה הבדיקות נשארו, עם התאמות. טבלת הלידים, שני הכלים, ההנחיות לסוכן, הממשק בעברית, הבדיקות והתרחישים נבנו מחדש. החלקים של המאפייה הוסרו. הפירוט ב-`architecture.md`, בסעיף "קוד הבסיס".
