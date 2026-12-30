"""Places written in another language. Data only: the matching code is in places.py.

To add a city or a language, add a line or a name here. Each entry is
(English name, its country in English, other ways to write it).
Leave the country empty for a country itself, or for a name that several countries use.
"""

# fmt: off
PLACES: list[tuple[str, str, list[str]]] = [
    # United Arab Emirates
    ("United Arab Emirates", "", ["الإمارات العربية المتحدة", "دولة الإمارات", "الإمارات"]),
    ("Dubai", "United Arab Emirates", ["دبي"]),
    ("Abu Dhabi", "United Arab Emirates", ["أبو ظبي", "أبوظبي"]),
    ("Sharjah", "United Arab Emirates", ["الشارقة"]),
    ("Ajman", "United Arab Emirates", ["عجمان"]),
    ("Al Ain", "United Arab Emirates", ["العين"]),
    ("Ras Al Khaimah", "United Arab Emirates", ["رأس الخيمة"]),
    ("Fujairah", "United Arab Emirates", ["الفجيرة"]),
    ("Umm Al Quwain", "United Arab Emirates", ["أم القيوين"]),
    # Saudi Arabia
    ("Saudi Arabia", "", ["المملكة العربية السعودية", "العربية السعودية", "السعودية"]),
    ("Riyadh", "Saudi Arabia", ["الرياض"]),
    ("Jeddah", "Saudi Arabia", ["جدة"]),
    ("Dammam", "Saudi Arabia", ["الدمام"]),
    ("Al Khobar", "Saudi Arabia", ["الخبر"]),
    ("Dhahran", "Saudi Arabia", ["الظهران"]),
    ("Jubail", "Saudi Arabia", ["الجبيل"]),
    ("Mecca", "Saudi Arabia", ["مكة المكرمة", "مكة"]),
    ("Medina", "Saudi Arabia", ["المدينة المنورة"]),
    ("Tabuk", "Saudi Arabia", ["تبوك"]),
    ("Yanbu", "Saudi Arabia", ["ينبع"]),
    ("Neom", "Saudi Arabia", ["نيوم"]),
    # Kuwait
    ("Kuwait", "", ["دولة الكويت", "الكويت"]),
    ("Kuwait City", "Kuwait", ["مدينة الكويت"]),
    ("Salmiya", "Kuwait", ["السالمية"]),
    ("Hawally", "Kuwait", ["حولي"]),
    ("Farwaniya", "Kuwait", ["الفروانية"]),
    ("Ahmadi", "Kuwait", ["الأحمدي"]),
    ("Jahra", "Kuwait", ["الجهراء"]),
    # Qatar
    ("Qatar", "", ["دولة قطر", "قطر"]),
    ("Doha", "Qatar", ["الدوحة"]),
    ("Lusail", "Qatar", ["لوسيل"]),
    ("Al Wakrah", "Qatar", ["الوكرة"]),
    ("Al Rayyan", "", ["الريان"]),  # also a district of Riyadh
    # Not a place, but written where one is expected
    ("Remote", "", ["العمل عن بعد", "عمل عن بعد", "عن بعد", "العمل من المنزل", "من المنزل"]),
]
# fmt: on

# Letters people swap when they type: any letter of a group matches the others.
SAME_LETTERS = ["اأإآٱ", "هة", "يىی", "كک"]
# Marks that change nothing: Arabic vowel signs, the stretching line, direction marks.
IGNORED_MARKS = (
    "\u0610-\u061a\u064b-\u065f\u0670\u0640\u200c-\u200f\u202a-\u202e\u2066-\u2069"
)
