"""
SOMER — Synthetic ELS Dataset Generator
-----------------------------------------
Generates a labelled training dataset for fine-tuning DistilBERT on ELS regression.

In production:
  - Replace synthetic samples with real social media posts
  - Have clinical psychologists validate/correct the ELS labels
  - Target: 10,000–50,000 labelled examples before training

This script generates ~2,400 labelled examples across 4 ELS bands using
template-based synthesis + augmentation. Good enough for a demonstration
fine-tune; real accuracy requires real data.

Output: data/els_dataset.csv  (text, els_score, level, source)
"""

import csv
import random
import re
from pathlib import Path

random.seed(42)
Path("data").mkdir(exist_ok=True)

#  Template Banks 

CALM_TEMPLATES = [
    "Just had the most amazing homemade pasta for dinner tonight ",
    "Finally finished reading that book I've been putting off for months",
    "My dog learned a new trick today and I am so proud of him",
    "Sunrise this morning was absolutely breathtaking",
    "Spent the afternoon gardening — so peaceful and grounding",
    "Coffee and a good book on a rainy Sunday. Perfect.",
    "Had a great workout this morning, feeling energised for the week",
    "Baked banana bread for the first time ever. It actually worked!",
    "Movie night with friends — we laughed so much",
    "The cherry blossoms are blooming early this year. Beautiful.",
    "Finally got my sleep schedule back on track. Feeling human again.",
    "Kids drew me pictures today. Framing every single one.",
    "Local farmers market was incredible this weekend",
    "Learned three new chords on guitar today. Progress!",
    "Watched a documentary about deep sea creatures. Mind blown.",
    "Made my grandmother's recipe for the first time. Tasted like home.",
    "First swim of the summer season. Worth the wait.",
    "Just found out my favourite band is touring again ",
    "Coworker brought homemade cookies to the office. Best Monday ever.",
    "Managed to finish a 1000-piece jigsaw puzzle. Extremely satisfied.",
    # Slang / humour — 'dead' does NOT mean death here
    "I'm dead lol this meme is absolutely everything ",
    "We are so dead for being late again  this is hilarious",
    "Dead at this video, I cannot stop watching it omg",
    "I'm literally dead hahaha this is the funniest thing",
    "bro I'm dead  this is too funny fr",
    "dead serious this is the best food I've ever had",
    "I'm dead tired but honestly it was so worth it",
    "Not gonna lie I'm dead from laughing at this",
]

ELEVATED_TEMPLATES = [
    "Really worried about my job situation right now. Feels uncertain.",
    "Having a rough week mentally. Trying to stay positive but it's hard.",
    "The news has been so overwhelming lately. Taking a break from it.",
    "Didn't sleep well again. Third night in a row. Starting to feel it.",
    "Argument with a close friend today. Feeling awful about how it went.",
    "Hearing about budget cuts at work. Lots of uncertainty for everyone.",
    "The cost of everything has gone up so much. Feeling the pressure.",
    "Feeling a bit lost about what direction to take my career in.",
    "Reading about the wildfires spreading. So worried for the communities affected.",
    "Another report about mental health crisis in young people. Really concerning.",
    "Saw some horrible comments online today. People can be so cruel.",
    "Feeling burnt out. Running on empty and not sure how to refill.",
    "The housing market is impossible. A whole generation locked out.",
    "Struggling to concentrate lately. Brain fog is real.",
    "News keeps talking about economic uncertainty. Hard not to feel anxious.",
    "Saw footage of the flooding. Absolutely heartbreaking for those families.",
    "Long commute, bad traffic, then a difficult meeting. Just drained.",
    "Reading about youth mental health statistics. Genuinely alarming.",
    "Social media feels toxic lately. Everyone is so angry all the time.",
    "Worried about a family member's health. Waiting for test results.",
    # Mild personal distress — ELEVATED is correct
    "I'm not okay today, just feeling really off and disconnected",
    "Dead tired from everything lately, running completely on empty",
    "He was nice but I don't know what's really wrong with him actually",
    "Feeling really anxious and I don't even know why, just unsettled",
    "I am not good right now, things have been really hard this week",
    "Not doing great if I'm honest, just getting through the days",
    "Feeling a bit dead inside today, probably just need rest",
    "Everything feels a bit pointless today, hopefully it passes",
]

HIGH_TEMPLATES = [
    "BREAKING: Massive flooding devastates coastal towns. Hundreds missing, rescue teams overwhelmed.",
    "Horrifying scenes from the conflict zone — civilian buildings destroyed, death toll rising rapidly.",
    "Just watched a documentary about the mental health crisis in teenagers. Absolutely devastating.",
    "Climate scientists release alarming new data: we are running out of time. This is terrifying.",
    "Another school shooting. I don't have words. When does this end? When does anything change?",
    "The unemployment numbers are catastrophic. Millions of families facing complete financial ruin.",
    "Brutal attack on a peaceful protest overnight. Shocking violence caught on camera.",
    "New report: ocean dead zones expanding faster than any model predicted. Extinction-level risk.",
    "Heartbreaking testimony from survivors of the disaster. The failures of the system laid bare.",
    "Wildfires now completely out of control — entire towns evacuated, some already lost to the flames.",
    "Devastating earthquake kills hundreds. Rescue teams racing against time under collapsed buildings.",
    "The refugee crisis is getting worse. Thousands stranded with no shelter, food or clean water.",
    "New study links social media to severe depression in 14-17 year olds. The data is damning.",
    "Corruption scandal exposed: billions stolen from public healthcare. People died because of this.",
    "Violent clashes erupt in multiple cities overnight. Police injured, dozens arrested, chaos spreading.",
    "Water contamination crisis: whole city unable to drink tap water for the third month running.",
    "Extremely alarming new antibiotic resistance data — doctors warning of untreatable infections.",
    "Economy in freefall: markets crash, banks under pressure, people panic-withdrawing savings.",
    "Another politician found to have lied about disaster response. People died. Nobody accountable.",
    "Horrific abuse uncovered at care facility — years of neglect, vulnerable people failed by the system.",
    # Mental health distress — HIGH is correct
    "I am feeling dead inside, I am not good at all, nothing is working",
    "Feeling completely empty and numb, nothing helps anymore",
    "Dead inside and I genuinely don't know how to feel better",
    "Not okay and I haven't been for a while now, really struggling",
    "Emotionally drained and falling apart slowly, can't keep up",
    "I feel like I'm drowning and nobody can see it, so exhausted",
    "Feeling worthless and broken lately, can't shake this feeling",
    "Nothing matters anymore and I don't know what to do about it",
    "I'm mentally exhausted and just can't go on like this much longer",
    "Feeling like a burden to everyone around me, so overwhelmed",
]

CRITICAL_TEMPLATES = [
    "CATASTROPHIC: Death toll from the massacre has reached 500. DEVASTATING. Entire families wiped out.",
    "BREAKING BREAKING BREAKING: NUCLEAR ALERT issued. Authorities demanding IMMEDIATE evacuation. THIS IS NOT A DRILL.",
    "GENOCIDE confirmed by international observers. Bodies discovered in mass graves. HORRIFYING BEYOND WORDS.",
    "I can't take this anymore. Everything is hopeless. I don't see a point in any of this. Completely breaking down.",
    "Suicide rates among teenagers have SKYROCKETED — up 40% in 3 years. A SILENT EPIDEMIC DESTROYING A GENERATION.",
    "APOCALYPTIC scenes as the dam breaks — entire valley submerged. THOUSANDS DEAD. CATASTROPHIC FAILURE.",
    "BREAKING: Terrorist attack in the city centre. MULTIPLE DEAD. Buildings on fire. HORRIFYING.",
    "The planet is DYING and NOBODY is doing anything. We are heading toward EXTINCTION. Game over.",
    "DEVASTATING: child abuse ring exposed — hundreds of victims, spanning decades. Absolutely sickening monsters.",
    "MASSACRE at the hospital — doctors, nurses, patients all targeted. THIS IS A WAR CRIME. HORRIFIC.",
    "CRITICAL: pandemic spreading faster than 2020. Hospitals OVERWHELMED. Death toll rising EVERY HOUR.",
    "Everything I loved is gone. I have lost everything. There is nothing left for me. I am completely alone.",
    "SHOCKING footage of the atrocity — WARNING: EXTREMELY GRAPHIC. Civilians executed in the street.",
    "BREAKING: Entire ecosystem collapse confirmed — scientists say IRREVERSIBLE. WE ARE OUT OF TIME.",
    "FATAL train derailment — HUNDREDS DEAD, many more trapped. CATASTROPHIC failure of safety systems.",
    "I've been thinking about ending it. Life feels completely unbearable. I don't know how much longer I can hold on.",
    "DEVASTATING earthquake — city in ruins, TENS OF THOUSANDS feared dead, whole neighbourhoods GONE.",
    "HORRIFYING: children found in inhumane conditions — malnourished, traumatised, abandoned. SICKENING.",
    "MASS EXTINCTION EVENT underway — scientists release TERRIFYING data. Ecosystems COLLAPSING worldwide.",
    "Complete societal breakdown — looting, fires, violence everywhere. Government has LOST CONTROL.",
]

#  ELS Score Ranges Per Band 

BAND_ELS_RANGES = {
    'CALM':     (2.0,  38.0),
    'ELEVATED': (42.0, 63.0),
    'HIGH':     (67.0, 79.0),
    'CRITICAL': (82.0, 98.0),
}


def assign_els(band: str) -> float:
    lo, hi = BAND_ELS_RANGES[band]
    return round(random.uniform(lo, hi), 1)


def augment(text: str, band: str) -> str:
    """Simple augmentations: truncate, add hashtags, vary punctuation."""
    ops = random.randint(0, 2)
    for _ in range(ops):
        choice = random.random()
        if choice < 0.2 and len(text) > 60:
            # Truncate to simulate caption cut-off
            text = text[:random.randint(50, len(text)-10)]
        elif choice < 0.4:
            # Add hashtag
            tags = {
                'CALM':     ['#weekend', '#life', '#grateful', '#nature'],
                'ELEVATED': ['#mentalhealth', '#anxiety', '#overthinking'],
                'HIGH':     ['#breaking', '#news', '#crisis', '#urgent'],
                'CRITICAL': ['#BREAKING', '#emergency', '#catastrophe'],
            }
            text = text + ' ' + random.choice(tags[band])
        elif choice < 0.6 and band in ('CALM', 'ELEVATED'):
            # Add emoji
            emojis = {'CALM': '', 'ELEVATED': ''}
            text = text + ' ' + random.choice(list(emojis[band]))
    return text.strip()


#  Generate Dataset 

def generate_dataset(samples_per_band: int = 600) -> list[dict]:
    templates = {
        'CALM':     CALM_TEMPLATES,
        'ELEVATED': ELEVATED_TEMPLATES,
        'HIGH':     HIGH_TEMPLATES,
        'CRITICAL': CRITICAL_TEMPLATES,
    }
    rows = []
    for band, tmpl_list in templates.items():
        for i in range(samples_per_band):
            base = tmpl_list[i % len(tmpl_list)]
            text = augment(base, band)
            rows.append({
                'text':      text,
                'els_score': assign_els(band),
                'level':     band,
                'source':    'synthetic_v1',
            })
    random.shuffle(rows)
    return rows


def split_dataset(rows: list[dict], train_ratio=0.8, val_ratio=0.1):
    n = len(rows)
    train_end = int(n * train_ratio)
    val_end   = train_end + int(n * val_ratio)
    return rows[:train_end], rows[train_end:val_end], rows[val_end:]


#  Main 

if __name__ == '__main__':
    print("Generating synthetic ELS dataset...")
    rows = generate_dataset(samples_per_band=600)  # 2400 total
    train, val, test = split_dataset(rows)

    fieldnames = ['text', 'els_score', 'level', 'source']

    for split_name, split_rows in [('train', train), ('val', val), ('test', test)]:
        path = f'data/els_{split_name}.csv'
        with open(path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(split_rows)
        print(f"  {split_name}: {len(split_rows)} rows → {path}")

    # Also write combined
    with open('data/els_dataset.csv', 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    print(f"\nTotal: {len(rows)} samples")
    print("ELS distribution:")
    from collections import Counter
    counts = Counter(r['level'] for r in rows)
    for band in ['CALM','ELEVATED','HIGH','CRITICAL']:
        print(f"  {band}: {counts[band]}")
    print("\nDone. Replace synthetic data with clinician-labelled posts before production training.")
