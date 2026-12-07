"""
Import products from a WooCommerce product export CSV into the shop tables.

    python -m database.imports.woocommerce_products <export.csv>            # dry run: report only, rolls back
    python -m database.imports.woocommerce_products <export.csv> --commit   # write to the database

Needs the usual db_* environment variables (see database/session.py). Refuses to run if the
products table already has rows, so it can't double-import.

What it does with the export:
- Every row becomes a product, imported OUT_OF_STOCK with stock_quantity 0 and visible = false.
- Rows with no supplier data (no "Meta: supplier" or "Meta: maingroup") are the WooCommerce theme's
  demo products ("Lorem ipsum" descriptions, and variations of them): they're imported with demo = true.
- sale_price is WooCommerce's "Regular price" rounded to 2dp (0.00 when blank). WooCommerce's own
  "Sale price" (a temporary discount) isn't imported; use the sales table for that.
- Barcodes and PIP codes come out of the export as floats ("5000347033049.0") with leading zeros
  lost. Barcodes of 8 or 11 digits are zero-padded to 13 digits, which is how the product images in
  S3 are named; shorter "barcodes" are dropped. PIP codes are zero-padded to 7 digits; 0 is dropped.
- "Meta: pmed" = "Pharmacy Medicine" sets pharmacy_only.
- Images: the WooCommerce image URLs aren't copied. A product that had at least one real image
  (not blank, not the placeholder) gets https://glad-product-images.s3.eu-west-2.amazonaws.com/<barcode>.jpg,
  but only if that object exists in S3 (checked with a HEAD request).
- Categories: WooCommerce had 8 categories and most products "Uncategorized", so categories are
  rebuilt as a two-level tree (CATEGORY_TREE) from the supplier's main group code
  ("Meta: maingroup") plus keyword rules on the product name, with the WooCommerce categories
  used as hints. A product in a subcategory is also linked to the department.
- WooCommerce tags are imported as tags.
"""
import argparse
import asyncio
import csv
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

import httpx
from sqlalchemy import func, select

from database import SessionLocal
from database.models import Categories, ProductImages, Products, StockStatus, Tags

IMAGE_BASE_URL = 'https://glad-product-images.s3.eu-west-2.amazonaws.com/'
PLACEHOLDER_IMAGE = 'placeholder2.png'


# ---------------------------------------------------------------------------------------------
# Category tree: department -> (description, {subcategory: (description, name regex)})
# Regexes are matched against the upper-cased product name.
# ---------------------------------------------------------------------------------------------

MEDICINES = 'Medicines'
VITAMINS = 'Vitamins & Supplements'
SKIN = 'Skin Care & Sun Care'
ORAL = 'Oral Care'
HAIR = 'Hair Care'
TOILETRIES = 'Toiletries & Hygiene'
FEMININE = 'Feminine Care'
SHAVING = "Shaving & Men's Grooming"
BABY = 'Baby & Child'
FIRST_AID = 'First Aid'
HOME_HEALTH = 'Home Health & Mobility'
FOOD = 'Food & Nutrition'
MEDICAL = 'Medical Supplies'

CATEGORY_TREE: dict[str, tuple[str, dict[str, tuple[str, str]]]] = {
    MEDICINES: (
        'Over-the-counter medicines for everyday ailments, including pharmacy-only (P) medicines '
        'that our pharmacist checks before your order is sent.',
        {
            'Pain Relief': (
                'Tablets, capsules, gels and patches for headaches, muscle and joint pain, and period pain.',
                r'PARACETAMOL|IBUPROFEN|NUROFEN|ANADIN|SOLPADEINE|ASPIRIN|CO-CODAMOL|\bPAIN|VOLTAROL|DEEP HEAT|'
                r'DEEP FREEZE|MIGRA|FEMINAX|SYNDOL|PANADOL|IBULEVE|NAPROXEN|ALVEDON|CALPOL|HEAT PATCH|'
                r'FLEXISEQ|PHORPAIN|CUPROFEN|HEADACHE|BALM.*TIGER|TIGER BALM|DEEP RELIEF|ANTI-INFLAMMATORY|\bRUB\b|'
                r'CURA[- ]?HEAT|BIOFREEZE|HEAT PADS?|RADIAN|ARNICA|COOLING|FEVER|ALKA[- ]SELTZER|POWDERS',
            ),
            'Cough, Cold & Flu': (
                'Relief for coughs, colds, flu, sore throats, blocked noses and sinus congestion.',
                r'COUGH|\bCOLD\b(?!\s*SORE)|\bFLU\b|LEMSIP|BEECHAMS|BENYLIN|ACTIFED|STREPSILS|LOZENGE|THROAT|'
                r'SUDAFED|OLBAS|VICKS|CATARRH|SINUS|NASAL|DECONGEST|TYROZETS|MUCUS|CHESTY|LINCTUS|'
                r'VAPOUR|OTRIVINE|STERIMAR|DIFFLAM|KARVOL|HALLS|COVONIA|CONGESTION|POTTERS|JAKEMANS|'
                r'MUCOGEL|SNUFFLE|FISHERMAN|CHLORASEPTIC|BUTTERCUP|BRONCHOSTOP|RICOLA|NEILMED|SNORING|SAMBUCOL|'
                r'MENTHOL CRYSTALS|NOSE|LOCKETS|DAY ?NURSE|NIGHT ?NURSE|EUCALYPTUS|GLYCERIN.*HONEY',
            ),
            'Allergy & Hay Fever': (
                'Antihistamine tablets, nasal sprays and eye drops for hay fever and allergies.',
                r'HAY\s?FEVER|ALLERG|CETIRIZINE|LORATADINE|PIRITON|CLARITYN|BENADRYL|PIRINASE|BECONASE|'
                r'FEXOFENADINE|ACRIVASTINE|ANTIHISTAMINE|PIRITEZE|ZIRTEK|BECLOMETASONE|NASOFAN|'
                r'OPTICROM|CHLORPHENAMINE|HAYMINE|BENACORT',
            ),
            'Digestive Health': (
                'Indigestion and heartburn remedies, laxatives, anti-diarrhoea, piles treatments and more.',
                r'RENNIE|GAVISCON|INDIGESTION|HEARTBURN|ANTACID|\bLAX|SENNA|DULCOLAX|FYBOGEL|IMODIUM|'
                r'DIARR|DIORALYTE|BUSCOPAN|COLPERMIN|\bWIND\b|\bPILES?\b|HAEMORR|ANUSOL|ANODESYN|'
                r'PREPARATION H|MILK OF MAGNESIA|LACTULOSE|MOVICOL|OMEPRAZOLE|NEXIUM|ZANTAC|PEPTO|'
                r'ESOMEPRAZOLE|THREADWORM|OVEX|MEBENDAZOLE|SENOKOT|BISACODYL|LOPERAMIDE|ALGICON|'
                r'MAALOX|PEPCID|RANITIDINE|ACIDEX|PEPTAC|SETLERS|BLOAT|CONSTIPATION|IBS\b|GLYCERIN.*SUPP|'
                r'ISPAGHULA|DIOCALM|ENTEROSGEL|MILPAR|DOCUSATE|DULCOEASE|NORMACOL|LACTOSE|\bENO\b|FRUIT SALTS|'
                r'ALKA[- ]SELTZER|COLLIS BROWNE|WINDEZE|GERMOLOIDS|ANUSOL|HEMOR|SIMETHICONE|INFACOL|DENTINOX|LIVER SALTS|'
                r'REHYDRATION|BISODOL|WINDSETTLERS|EPSOM',
            ),
            'Skin Treatments': (
                'Creams and ointments for eczema, fungal infections, cold sores, bites, warts, acne and head lice.',
                r'ECZEMA|PSORIASIS|HYDROCORTISONE|ANTISEPTIC|SAVLON|GERMOLENE|COLD\s*SORE|ZOVIRAX|'
                r'ACICLOVIR|FUNGAL|DAKTARIN|LAMISIL|ATHLETE|VERRUCA|\bWARTS?\b|BAZUKA|HEAD LICE|HEDRIN|'
                r'LYCLEAR|FULL MARKS|ACNE|ACNECIDE|QUINODERM|SUDOCREM|DIPROBASE|DOUBLEBASE|CETRABEN|'
                r'EPADERM|EMOLLIENT|E45|OILATUM|\bSCARS?\b|\bBURNS?\b|\bBITES?\b|\bSTINGS?\b|'
                r'CROTAMITON|EURAX|SCABIES|DERMOL|ZEROBASE|BALNEUM|ITCH|TERBINAFINE|CLOTRIMAZOLE|'
                r'MICONAZOLE|BLEMISH|SPOT|FREEDERM|DUOFILM|SCHOLL.*(?:WART|VERRUCA)|WARTNER|CURANAIL|'
                r'NAIL INFECTION|DANDRUFF|NIZORAL|CAPASAL|T/GEL|POLYTAR|ALPHOSYL|ANTHISAN|CALAMINE|'
                r'TCP|DETTOL CREAM|VIRASOOTHE|FENISTIL|BLISTEX.*MEDPLUS|AVEENO|DERMALEX|DERMACOOL|LANACANE|'
                r'DAKTACORT|POXCLIN|CHICKEN ?POX|DERBAC|ROSACEA|EXCILOR|CYMEX|FLEXITOL|UREA|TEA TREE|'
                r'REGAINE|HAIR LOSS|ELAVE|DERMO|BELLS.*OIL|WITCH HAZEL|SALICYLIC|ZINC.*CREAM|NITCOMB|EXOREX|AQUAPHOR|'
                r'ALMOND OIL|SCALP',
            ),
            'Eye & Ear Care': (
                'Eye drops, eye washes, contact lens solutions, ear drops and earwax removal.',
                r'\bEYES?\b|OPTREX|HYLO|\bEARS?\b|OTEX|EARWAX|EAR WAX|CERUMOL|RENU|CONTACT LENS|'
                r'VISCOTEARS|BROLENE|GOLDEN EYE|MURINE|SYSTANE|BLEPHACLEAN|EYEDROP|THEALOZ|ARTELAC|'
                r'CLINITAS|EARCALM|AUDISPRAY|EXTEROL|MOLCER|OLIVE OIL.*EAR|EARPLUG|QUIES|OPTI-?FREE|EAROL|VISMED|'
                r'\bLENS|\bMPS\b|HYCOSAN|EYELIFT|EYEBATH|IRISEPT',
            ),
            'Sleep & Relaxation': (
                'Short-term sleep aids and herbal remedies for stress and relaxation.',
                r'SLEEP|NYTOL|SOMINEX|KALMS|NIGHTOL|VALERIAN|STRESS|RESCUE REMEDY|DORMEASAN|NUROLASE|'
                r'RELAX|CALM\b|PROMETHAZINE|PHENERGAN|DIPHENHYDRAMINE|\bRESCUE\b|\bBACH\b|SNORE',
            ),
            'Sexual Health & Family Planning': (
                'Condoms, lubricants, pregnancy and ovulation tests.',
                r'CONDOM|DUREX|LUBRICANT|\bLUBE\b|PREGNANCY|CLEARBLUE|OVULATION|K-?Y\b|SILDENAFIL|VIAGRA|'
                r'PASANTE|MATES|SKYN|SYLK|REPLENS|FERTILITY|PREG\b|K Y\b',
            ),
            "Women's Health": (
                'Treatments for thrush and cystitis, and other women\'s health products.',
                r'THRUSH|CYSTITIS|CANES|CYSTOPURIN|CANESFLOR|CANESBALANCE|BV\b|BALANCE ACTIV|'
                r'VAGISIL|GYNO|CANDIDA|POTASSIUM CITRATE|CRANBERRY',
            ),
            'Stop Smoking': (
                'Nicotine replacement gum, patches, lozenges, sprays and inhalators.',
                r'NICORETTE|NIQUITIN|NICOTINE|NICOTINELL|NICABATE|CRAFE AWAY|CIGARETTE',
            ),
            'Travel Health': (
                'Travel sickness tablets, insect repellents and other holiday essentials.',
                r'TRAVEL|SEASICK|KWELLS|STUGERON|QUELLS|INSECT|REPELL|\bDEET\b|JUNGLE FORMULA|MOSI|'
                r'SMIDGE|AUTAN|AFTER BITE|SEA-?BAND|JOY-?RIDES|AVOMINE',
            ),
        },
    ),
    VITAMINS: (
        'Multivitamins, single vitamins and minerals, fish oils, probiotics and other supplements.',
        {},
    ),
    SKIN: (
        'Moisturisers, emollients, sun protection, after-sun and lip care.',
        {
            'Sun Care': (
                'Sun creams, sprays and after-sun for adults, children and sensitive skin.',
                r'\bSPF|\bSUN|DELPH|ULTRASUN|ALTRUIST|AMBRE SOLAIRE|NIVEA SUN|P20|PIZ BUIN|HAWAIIAN TROPIC|'
                r'BANANA BOAT|TAN\b|TANNING|BRONZ',
            ),
            'Lip Care': (
                'Lip balms and treatments for dry and chapped lips.',
                r'\bLIPS?\b|BLISTEX|CARMEX|LYPSYL|CHAPSTICK|LABELLO|LIPSORE',
            ),
            'Antiseptics, Bites & Stings': (
                'Antiseptic creams, insect repellents and bite and sting relief.',
                r'GERMOLENE|AFTER ?BITE|INSECT|REPELL|JUNGLE|BEN\'S|SAVLON|ANTISEPTIC|\bBITES?\b|\bSTINGS?\b|SMIDGE|MOSI',
            ),
            'Moisturisers & Emollients': (
                'Creams, lotions and emollients for dry, sensitive and everyday skin.',
                r'CREAM|\bCRM\b|LOTION|EMOLLIENT|MOISTUR|BALM|E45|CETRABEN|CETAPHIL|DIPROBASE|AVEENO|'
                r'OILATUM|DOUBLEBASE|ZEROBASE|ATRIXO|PALMER|NIVEA|EUCERIN|VASELINE|BODY BUTTER|'
                r'ASTRAL|GLYCERIN|AQUEOUS|SERUM|DERMALEX|BIO-?OIL|\bOIL\b|SEQUADERMA|CUTICLE',
            ),
        },
    ),
    ORAL: (
        'Toothpaste, toothbrushes, mouthwash, denture care and mouth ulcer treatments.',
        {
            'Toothpaste': ('Everyday, whitening, sensitive and children\'s toothpaste.', r'T/PASTE|TOOTHPASTE|\bTP\b|PASTE|TOOTHPOWDER|ANTI STAIN|TOTAL\b|WHITE\b'),
            'Toothbrushes': ('Manual toothbrushes and replacement heads.', r'T/BRUSH|TOOTHBRUSH|\bTB\b|\bT/B\b|BRUSH|ELECTRIC'),
            'Mouthwash': ('Mouthwashes and rinses.', r'M/WASH|MOUTHWASH|RINSE|FLUORIGARD|ALCOHOL FREE'),
            'Floss & Interdental': ('Dental floss, tape and interdental brushes.', r'FLOSS|EXPANDING TAPE|INTERDENTAL|TEPE|DENTAL TAPE|PICKS?\b'),
            'Denture Care': ('Denture adhesives and cleaning tablets.', r'DENTURE|POLIGRIP|STERADENT|FIXODENT|SUPERGRIP|DENTU'),
            'Mouth Care & Teething': (
                'Treatments for mouth ulcers, sore gums, dry mouth and teething.',
                r'ULCER|BONJELA|ORAJEL|IGLU|TEETH(?:ING|A)|ANBESOL|GENGIGEL|SOOTHING GEL|DENTAL GEL|SALIVA|BIOTENE|DRY MOUTH|DENTEMP|DISCLOSING',
            ),
        },
    ),
    HAIR: (
        'Shampoo, conditioner, styling products and hair colour.',
        {
            'Shampoo & Conditioner': ('Shampoos, conditioners and treatments.', r'SHAMPOO|\bCOND\b|CONDITIONER|SHAMP|S/POO|MIRACLE|2IN1|5IN1'),
            'Hair Styling': ('Hairspray, gel, mousse and wax.', r'SPRAY|\bGEL\b|MOUSSE|\bWAX\b|H/SPRAY|STYLING|HEAT|FRIZZ|SERUM'),
            'Hair Colour': ('Hair dyes, toners and colour care.', r'COLOUR|\bDYE|TONER|BLONDE|SILVERISING|GREY|HENNA'),
        },
    ),
    TOILETRIES: (
        'Deodorants, soaps and body washes, talc, hand sanitisers and incontinence products.',
        {
            'Deodorants & Body Sprays': ('Deodorants, antiperspirants and body sprays.', r'\bDEO|ANTI-?PERSP|BODY SPRAY|DRICLOR|ROLL[- ]ON|PERSPIREX|MAX PRO|\[STICK\]|COMPRESSED|\bAERO\b|\bAPA\b'),
            'Soap, Bath & Body Wash': ('Soap, shower gel, bath products and hand wash.', r'SOAP|WASH|SHOWER|\bBATH|HAND GEL|SANITI|TALC|\bBAR\b|WIPES|FRESH-UPS'),
            'Incontinence Pads & Pants': (
                'Pads, pants and liners for bladder weakness.',
                r'DEPEND|DISCREET|TENA\b|INCONTIN|BLADDER',
            ),
        },
    ),
    FEMININE: ('Sanitary towels, tampons and panty liners.', {}),
    SHAVING: ('Razors, blades, shaving foam and gel, aftershave and men\'s grooming.', {}),
    BABY: (
        'Baby food and milk, nappy care, teething and children\'s health.',
        {
            'Baby Food & Milk': (
                'Baby milk, jars and pouches for every stage.',
                r'\bJARS?\b|MILK|APTAMIL|COW (?:&|AND) GATE|C&G|\bCG\b|HIPP|\bSMA\b|STAGE|PUREE|POUCH|RUSK|INFANT|BISCUIT',
            ),
            'Baby Health & Nappy Care': (
                'Nappy rash and barrier creams, teething remedies, thermometers and baby skin care.',
                r'NAPPY|BARRIER|ZINC|CASTOR|TEETH|BEPANTHEN|THERMOMETER|\bBABY\b|SOOTHING|FEVER|DRAPOLENE|SUDOCREM|INFACOL|DENTINOX|COLIC',
            ),
        },
    ),
    FIRST_AID: (
        'Plasters, bandages, dressings, tapes and supports for minor injuries.',
        {
            'Plasters': ('Fabric, waterproof, blister and children\'s plasters.', r'PLASTER|STRIPS|BLISTER|ELASTOPLAST(?!.*(?:TAPE|STRAPPING))|D/STRIP|WASHPROOF|WATERPROOF|AQUA PROTECT|FAMILY PACK'),
            'Bandages & Dressings': ('Bandages, dressings, gauze and tapes.', r'BANDAGE|DRESSING|GAUZE|\bTAPE\b|SWAB|TUBIGRIP|CREPE|LINT|ZINC\.?O\.?P|STRAPPING|SPORTSTAPE'),
            'Supports & Braces': ('Supports and braces for knees, wrists, ankles and backs.', r'FUTURO|SUPPORT|BRACE|SPLINT|SLING'),
        },
    ),
    HOME_HEALTH: (
        'Foot care, mobility and daily living aids, thermometers and health monitors.',
        {
            'Foot Care': ('Corn and callus treatments, insoles and foot care tools.', r'CORN|CALLOUS|CALLUS|HEEL|INSOLE|\bTOES?\b|BUNION|\bFOOT|\bFEET|CARNATION|SCHOLL|NAIL|HARD SKIN|BLIST|COMPEED|VERRUCA|\bWART'),
            'Mobility & Daily Living': ('Walking sticks, urinals and aids for everyday living.', r'WALKING|\bSTICK\b|URINAL|COMMODE|BATH SEAT|\bRAIL\b|REACHER|PILL|B/LIFE|BETTERLIFE|CUSHION'),
            'Health Monitors & Devices': (
                'Thermometers, blood pressure monitors, blood glucose testing and nebulisers.',
                r'ACCU-?CHEK|GLUCOSE|BLOOD|LANCET|THERMOMETER|PRESSURE|MONITOR|BEURER|TEST STRIP|OXIMETER|NEBULI|\bEMS\b|TENS\b|\bEM\d',
            ),
            'Hygiene & Cleaning': (
                'Antiseptic disinfectants, hand gels and cleaning wipes.',
                r'DETTOL|FLASH|HAND HYGI|DISINFECT|WIPES|SANITI|BLEACH|MILTON',
            ),
        },
    ),
    FOOD: ('Nutrition drinks and shakes, glucose tablets, sweeteners and diet products.', {}),
    MEDICAL: (
        'Stoma, continence, wound care and compression products, usually supplied on prescription.',
        {
            'Stoma Care': (
                'Colostomy, ileostomy and urostomy bags and accessories.',
                r'COLOSTOMY|ILEOSTOMY|UROSTOMY|STOMA|OSTOMY|ASSURA|ESTEEM|SENSURA|ALTERNA|FLANGE|'
                r'BARRIER|ADHESIVE REMOVER|APPEEL|NILTAC|SILESSE|BRAVA|DANSAC|PELICAN|IRRIGATION|'
                r'MOLDABLE|CONVEX|SALTS|SECURICARE|NOVALIFE|MODERMA|CLIMACARE|ORABASE|STOMAHESIVE|'
                r'DURAHESIVE|NATURA|COMBIHESIVE|ACTIVLIFE|AURA|PROTECTIVE RINGS?|FILTRODOR|FILTER|CLAMP|COLODRESS|POUCH|'
                r'BRAVA|EAKIN|DERMA GARD|BAG COVER|CONVATEC.*(?:RING|SEAL)|DEODORANT.*(?:STOMA|POUCH)|LIMONE|ADAPT|HOLLISTER|OSTOSEAL',
            ),
            'Continence & Catheters': (
                'Catheters, sheaths, leg and night bags and continence accessories.',
                r'CATH|SHEATH|CONVEEN|LEG BAG|NIGHT BAG|URINE|URINAL|SPEEDICATH|LOFRIC|BARDIA|FOLEY|'
                r'OPTIMA|INCONTIN|SIMPLA|LINC|DRAINAGE|STRAP|HOLDER|VALVE|FLIP|SELF-?CATH|HYDROPHILIC|'
                r'MANFRED|ROCHESTER|ACTREEN|\bTENA\b|\bPADS?\b|LUBRISIL|BARDEX|\bTRAY\b|BELLY BAG',
            ),
            'Wound Care & Dressings': (
                'Dressings, bandages and tapes for wound care.',
                r'DRESSING|ALGINATE|\bFOAM\b|HYDROCOLLOID|BIATAIN|ALLEVYN|ADVAZORB|ASKINA|MEPILEX|AQUACEL|'
                r'KALTOSTAT|XTRASORB|GAUZE|SWAB|BANDAGE|TUBULAR|COVERFLEX|TUBIFAST|TUBIGRIP|\bTAPE\b|'
                r'MICROPORE|INADINE|ACTICOAT|SILVER|ISLAND|BORDER|\bFILM\b|TEGADERM|OPSITE|K-BAND|'
                r'CREPE|COBAN|PASTE|ACTIFORM|CUTIMED|SORBACT|DURAFIBER|KERRA|MELOLIN|MEPORE|'
                r'PRIMAPORE|URGO|IODOFLEX|ZETUVIT|EXU-?DRY|LYOFOAM|COMFEEL|DUODERM|GRANUFLEX|'
                r'HYDROGEL|INTRASITE|PURILON|ACTIVHEAL|SORBSAN|ATRAUMAN|N-A DRESSING|JELONET|'
                r'CELLONA|SOFFBAN|K-LITE|K-SOFT|ELSET|ACTICO|COMPRILAN|ROSIDAL|PROFORE|K-TWO|'
                r'URGOK2|SURGIPAD|CLINIPORE|STERI-?STRIP|LEUKOSTRIP|SKINTACT|EASIFIX|SILFLEX|NU-?GEL|ACTISORB|COSMOPOR|'
                r'FLAMINAL|CRINX|BANDGE|ACTI-?FAST|TUB BAND|CLINIFAST (?:BLUE|GREEN|RED|YELLOW|BEIGE)|'
                r'COMFIFAST (?:BLUE|GREEN|RED|YELLOW|BEIGE)|BENEHOLD|\bDRESS\b|ABSORB|ALGISITE|SUPRASORB|POLYMEM|'
                r'TIELLE|VERSIVA|HYDROFIBER|IODOSORB|OCTENILIN|PRONTOSAN|MEDIHONEY|ACTIVON|L-?MESITRAN|CAVILON|'
                r'LBF|SILVERCEL|CICA[- ]?CARE|MEPITEL|ADAPTIC|DRESSFORM|BACTIGRAS|CUTICELL|DEBRISOFT|CILTECH|SILICONE GEL',
            ),
            'Compression Hosiery': (
                'Compression stockings, socks, tights and arm sleeves.',
                r'HOSIERY|ACTIVA|ACTILYMPH|\bSTOCK|\bCL[123]\b|MMHG|COMPRESSION|\bSOCKS?\b|TIGHTS|ARM SLEEVE|'
                r'JUZO|MEDIVEN|SIGVARIS|ACTIGLIDE|LINERS|THIGH|B/KNEE|BELOW KNEE|KNEE HIGH|SOLARIS|'
                r'HADDENHAM|DUOMED|SECURE|ACTIMOVE|ACTILYMPH|ACTIBAND',
            ),
            'Diabetes & Injection Supplies': (
                'Pen needles, insulin pens, lancets and sharps bins.',
                r'PEN NDL|PEN NEEDLE|AUTOPEN|INSULIN|INS PEN|LANCET|GLUCO|MICROFINE|\bBD\b|NOVOFINE|MYLIFE|SHARPS|'
                r'NEEDLE|SYRINGE|FINGER ?PRICK|UNIFINE|GLUCOJECT|INJEX|CLICKFINE|ACCU-?CHEK|ACCUTREND|CONTROL SOLUTION',
            ),
            'Respiratory': (
                'Inhaler spacers, peak flow meters and airway clearance devices.',
                r'SPACER|ACAPELLA|AEROCHAMBER|VOLUMATIC|PEAK FLOW|NEBULI|INHALER|FLUTTER|PARI\b|HALER',
            ),
            'Dermatology Garments': (
                'Garments for eczema and wound dressing retention: vests, leggings, mittens and pyjamas.',
                r'DERMASILK|SKINNIES|CLAVA|LEGGINS|\bVEST\b|LEGGINGS|PYJAMAS|MITTENS|BODYSUIT|\bTIGHTS\b.*(?:CLINIFAST|COMFIFAST)|'
                r'(?:CLINIFAST|COMFIFAST).*(?:GLOVES|SOCKS|TIGHTS)',
            ),
            'Gloves & Clinical Sundries': (
                'Disposable gloves, aprons, eye baths and shades, finger stalls and other clinical sundries.',
                r'GLOVE(?!.*(?:CLINIFAST|COMFIFAST))|APRON|WIPES|SPATULA|SPECIMEN|BOWL|TWEEZER|SCISSOR|'
                r'FORCEPS|PROBE|DISPOSABLE|STERILE|CANNULA|TONGUE|EYE SHADE|EYE BATH|DROPPER|\bCOMB\b|'
                r'FINGER STALL|FINGER ?COTS|COTTON WOOL|AUTODROP|CAUSTIC|BRAY|PESSARY|AMIELLE|DILATOR|MEASURE|SPOON|PILL|TABLET CUTTER|CRUSHER',
            ),
        },
    ),
}

DEPARTMENT_ORDER = [
    MEDICINES, VITAMINS, SKIN, ORAL, HAIR, TOILETRIES, FEMININE, SHAVING, BABY, FIRST_AID,
    HOME_HEALTH, FOOD, MEDICAL,
]

# Supplier main group code -> department
MAINGROUP_DEPARTMENT = {
    5: MEDICAL, 6: MEDICINES, 7: BABY, 8: FOOD, 9: HAIR, 10: SHAVING, 11: TOILETRIES,
    12: ORAL, 13: SKIN, 14: HOME_HEALTH, 15: FIRST_AID, 16: FEMININE, 24: HOME_HEALTH,
}

# WooCommerce category -> department, used as an extra signal
WOO_CATEGORY_DEPARTMENT = {
    'GSL Medicines': MEDICINES, 'Skin Care': SKIN, 'Vitamins & Supplements': VITAMINS,
    'Bath & Hair': HAIR, 'First Aid': FIRST_AID, 'Baby Care': BABY, 'DT/PS Sundries': MEDICAL,
}

VITAMIN_PATTERN = re.compile(
    r'VITAMIN|\bVITS?\b|MULTIVIT|MULTI-?VIT|OMEGA|COD LIVER|FISH OIL|SEVEN SEAS|CENTRUM|BEROCCA|PERFECTIL|'
    r'PREGNACARE|WELLMAN|WELLWOMAN|WELLKID|VITABIOTICS|FEROGLOBIN|FERROGLOBIN|\bIRON\b|\bZINC\b|MAGNESIUM|'
    r'CALCIUM|GLUCOSAMINE|JOINT|PROBIOTIC|BIO-?KULT|BASSETTS|HALIBORANGE|FOLIC|SOLGAR|COLLAGEN|'
    r'ECHINACEA|GINKGO|TURMERIC|MULTIBIONTA|SUPPLEMENT|\bD3\b|\bB12\b|SPATONE|OSTEOCARE|IMMUNACE|'
    r'VISIONACE|MENOPACE|FEMBALANCE|CHEWABLE.*VIT|GUMMIES|EVENING PRIMROSE|STARFLOWER|GINSENG|'
    r'CRANBERRY CAPS|FORCEVAL|SANATOGEN|HAIR SKIN|ACIDOPHILUS|GOPO|JOINTACE|VITA|FERROUS|KIDDIVITE|'
    r'ABIDEC|DALIVIT|NEUROVITAN|OPTIMAX|MACUSHIELD|PRESERVISION|LUTEIN|GLUCOS|CHONDROITIN|NOURKRIN|'
    r'CAPSULES?.*\d+ ?MG.*(?:OIL|EXTRACT)',
)

# Products in the oral care department that sit under Medicines by main group
MEDICINE_TO_ORAL = re.compile(r'TEETHING|CALGEL|ULCER|BONJELA|ORAJEL|IGLU|ANBESOL|GENGIGEL|CORSODYL|DENTURE|STERADENT|POLIGRIP|FIXODENT|TOOTH|T/PASTE|MOUTHWASH')


# Skin care brands that the supplier files under medicines
MEDICINE_TO_SKIN = re.compile(r'CETAPHIL|EUCERIN|AQUAPHOR|AVEENO|E45|CERAVE|LA ROCHE')


def slugify(value: str) -> str:
    value = value.lower().replace('&', ' and ').replace("'", '')
    return re.sub(r'[^a-z0-9]+', '-', value).strip('-')


def subcategories_for(department: str, name: str) -> list[str]:
    return [sub for sub, (_, pattern) in CATEGORY_TREE[department][1].items() if re.search(pattern, name)]


def categorise(name: str, maingroup: int | None, woo_categories: list[str]) -> set[str]:
    """Category names (departments and subcategories) for one product."""
    upper = name.upper()
    departments: set[str] = set()

    group_department = MAINGROUP_DEPARTMENT.get(maingroup) if maingroup is not None else None
    woo_departments = {WOO_CATEGORY_DEPARTMENT[c] for c in woo_categories if c in WOO_CATEGORY_DEPARTMENT}

    if group_department in (MEDICINES, None):
        # The supplier's medicines group also holds vitamins and oral care: split them off by keyword
        if VITAMIN_PATTERN.search(upper) or VITAMINS in woo_departments:
            departments.add(VITAMINS)
        if MEDICINE_TO_ORAL.search(upper):
            departments.add(ORAL)
        if MEDICINE_TO_SKIN.search(upper):
            departments.add(SKIN)
        if group_department == MEDICINES:
            if not (departments - {SKIN}) or subcategories_for(MEDICINES, upper):
                departments.add(MEDICINES)
        else:  # no main group (WooCommerce-only products): go by keywords and WooCommerce categories
            if subcategories_for(MEDICINES, upper) or MEDICINES in woo_departments:
                departments.add(MEDICINES)
            if subcategories_for(SKIN, upper):
                departments.add(SKIN)
    else:
        departments.add(group_department)

    # Hand-set WooCommerce categories add to the above. "GSL Medicines" is left out: it's a legal
    # class that WooCommerce also put on vitamins and skin care, and was used above already.
    departments |= woo_departments - {MEDICINES}

    result = set(departments)
    for department in departments:
        result.update(subcategories_for(department, upper))
    return result


# ---------------------------------------------------------------------------------------------
# Field clean-up
# ---------------------------------------------------------------------------------------------

def clean_number(value: str) -> str | None:
    value = (value or '').strip()
    if value.endswith('.0'):
        value = value[:-2]
    return value if value.isdigit() else None


def clean_barcode(value: str) -> str | None:
    code = clean_number(value)
    if code is None or len(code) < 8:
        return None
    if len(code) in (8, 11):  # leading zeros lost when the export turned it into a float
        code = code.zfill(13)
    return code


def clean_pipcode(value: str) -> str | None:
    code = clean_number(value)
    if code is None or int(code) == 0 or len(code) > 7:
        return None
    return code.zfill(7)


def clean_price(value: str) -> Decimal:
    value = (value or '').strip()
    return Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) if value else Decimal('0.00')


def clean_maingroup(value: str) -> int | None:
    try:
        return int(float(value))
    except ValueError:
        return None


def is_demo(row: dict[str, str]) -> bool:
    """Theme demo content: every real product came from the supplier feed with a supplier and main group."""
    return not row['Meta: supplier'].strip() and not row['Meta: maingroup'].strip()


def has_real_image(images: str) -> bool:
    return any(url.strip() and PLACEHOLDER_IMAGE not in url for url in images.split(','))


async def existing_images(barcodes: set[str]) -> set[str]:
    """Barcodes whose <barcode>.jpg exists in the images bucket. (S3 answers 403, not 404, for a missing object.)"""
    found: set[str] = set()
    semaphore = asyncio.Semaphore(40)

    async with httpx.AsyncClient(timeout=20) as client:
        async def check(barcode: str) -> None:
            async with semaphore:
                for attempt in range(3):
                    try:
                        response = await client.head(f'{IMAGE_BASE_URL}{barcode}.jpg')
                    except httpx.HTTPError:
                        await asyncio.sleep(1 + attempt)
                        continue
                    if response.status_code == 200:
                        found.add(barcode)
                    return
                raise RuntimeError(f'Could not check the image for {barcode}')

        await asyncio.gather(*(check(b) for b in barcodes))
    return found


# ---------------------------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------------------------

@dataclass
class Report:
    warnings: list[str] = field(default_factory=list)
    counts: Counter = field(default_factory=Counter)
    category_counts: Counter = field(default_factory=Counter)
    uncategorised: list[str] = field(default_factory=list)
    missing_images: list[str] = field(default_factory=list)


def run(csv_path: str, commit: bool) -> Report:
    report = Report()
    with open(csv_path, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))

    barcodes = {r['ID']: clean_barcode(r['Meta: barcode']) for r in rows}
    seen: dict[str, str] = {}
    for woo_id, code in barcodes.items():
        if code and code in seen:
            report.warnings.append(f'Barcode {code} on WooCommerce products {seen[code]} and {woo_id}: kept on the first only')
            barcodes[woo_id] = None
        elif code:
            seen[code] = woo_id

    wanted_images = {barcodes[r['ID']] for r in rows if barcodes[r['ID']] and has_real_image(r['Images'])}
    print(f'Checking {len(wanted_images)} images in S3...', file=sys.stderr)
    found_images = asyncio.run(existing_images(wanted_images))

    session = SessionLocal()
    try:
        if session.scalar(select(func.count()).select_from(Products)):
            raise SystemExit('The products table already has rows: refusing to import twice.')
        if session.scalar(select(func.count()).select_from(Categories)) or session.scalar(select(func.count()).select_from(Tags)):
            raise SystemExit('The categories or tags table already has rows: refusing to import over them.')

        categories: dict[str, Categories] = {}
        for order, department in enumerate(DEPARTMENT_ORDER):
            description, subs = CATEGORY_TREE[department]
            parent = Categories(name=department, slug=slugify(department), description=description, sort_order=order)
            categories[department] = parent
            for sub_order, (sub, (sub_description, _)) in enumerate(subs.items()):
                categories[sub] = Categories(
                    name=sub, slug=slugify(sub), description=sub_description, sort_order=sub_order, parent=parent
                )
        session.add_all(categories.values())

        tags: dict[str, Tags] = {}
        slugs: set[str] = set()

        for r in rows:
            name = ' '.join(r['Name'].split())
            barcode = barcodes[r['ID']]
            short = r['Short description'].strip()
            description = r['Description'].strip() or (short if short and short.upper() != name.upper() else None)

            slug = slugify(name) or f'product-{r["ID"]}'
            if slug in slugs:
                slug = f'{slug}-{barcode or r["ID"]}'
            slugs.add(slug)

            product = Products(
                name=name,
                slug=slug,
                description=description,
                trade_price=None,
                sale_price=clean_price(r['Regular price']),
                stock=StockStatus.OUT_OF_STOCK,
                stock_quantity=0,
                visible=False,
                demo=is_demo(r),
                pharmacy_only=bool(r['Meta: pmed'].strip()),
                barcode=barcode,
                pipcode=clean_pipcode(r['Meta: pipcode']),
            )

            if r['Meta: pipcode'].strip() and product.pipcode is None and clean_number(r['Meta: pipcode']) not in (None, '0'):
                report.warnings.append(f'{name}: PIP code {r["Meta: pipcode"]!r} is longer than 7 digits, not imported')
            if r['Meta: barcode'].strip() and clean_barcode(r['Meta: barcode']) is None:
                report.warnings.append(f'{name}: barcode {r["Meta: barcode"]!r} is too short, not imported')
            if product.sale_price == 0:
                report.counts['no price (0.00)'] += 1
            if product.pharmacy_only:
                report.counts['pharmacy only'] += 1
            if product.demo:
                report.counts['demo'] += 1

            if has_real_image(r['Images']):
                if barcode and barcode in found_images:
                    product.images.append(ProductImages(url=f'{IMAGE_BASE_URL}{barcode}.jpg', alt_text=name, sort_order=0))
                    report.counts['with image'] += 1
                elif barcode:
                    report.missing_images.append(f'{barcode}  {name}')
                else:
                    report.counts['had an image but no barcode'] += 1

            woo_categories = [c.strip() for c in r['Categories'].split(',') if c.strip()]
            names = categorise(name, clean_maingroup(r['Meta: maingroup']), woo_categories)
            product.categories = [categories[n] for n in sorted(names)]
            if names:
                report.category_counts.update(names)
            else:
                report.uncategorised.append(name)

            for tag_name in (t.strip() for t in r['Tags'].split(',')):
                if tag_name:
                    if tag_name not in tags:
                        tags[tag_name] = Tags(name=tag_name, slug=slugify(tag_name))
                    product.tags.append(tags[tag_name])

            session.add(product)
            report.counts['products'] += 1

        session.flush()
        report.counts['categories'] = len(categories)
        report.counts['tags'] = len(tags)
        if commit:
            session.commit()
        else:
            session.rollback()
    finally:
        session.close()
    return report


def print_report(report: Report, commit: bool) -> None:
    print('COMMITTED' if commit else 'DRY RUN (rolled back)')
    for key, value in report.counts.items():
        print(f'  {key}: {value}')
    print('\nProducts per category:')
    for department in DEPARTMENT_ORDER:
        print(f'  {department}: {report.category_counts[department]}')
        for sub in CATEGORY_TREE[department][1]:
            print(f'      {sub}: {report.category_counts[sub]}')
    print(f'\nUncategorised: {len(report.uncategorised)}')
    for name in report.uncategorised:
        print(f'  {name}')
    print(f'\nHad a real image but no {IMAGE_BASE_URL}<barcode>.jpg in S3: {len(report.missing_images)}')
    for line in report.missing_images:
        print(f'  {line}')
    print(f'\nWarnings: {len(report.warnings)}')
    for warning in report.warnings:
        print(f'  {warning}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('csv_path')
    parser.add_argument('--commit', action='store_true', help='write to the database (default: dry run)')
    args = parser.parse_args()
    print_report(run(args.csv_path, args.commit), args.commit)
