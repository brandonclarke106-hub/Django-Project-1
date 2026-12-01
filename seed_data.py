"""Loads the topics and entries from the Data Entry slides.
(Same result as typing them into the admin site by hand.)"""
import os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "learning_log.settings")

import django
django.setup()

from MainApp.models import Topic, Entry

chess, _ = Topic.objects.get_or_create(text="Chess")
climbing, _ = Topic.objects.get_or_create(text="Rock Climbing")

entries = [
    (chess, "The opening is the first part of the game, roughly the first ten moves "
            "or so. In the opening, it's a good idea to do three things—bring out "
            "your bishops and knights, try to control the center of the board, and "
            "castle your king."),
    (chess, "In the opening phase of the game, it's important to bring out your "
            "bishops and knights. These pieces are powerful and maneuverable enough "
            "to play a significant role in the beginning moves of a game."),
    (climbing, "One of the most important concepts in climbing is to keep your weight "
               "on your feet as much as possible. There's a myth that climbers can hang "
               "all day on their arms. In reality, good climbers have practiced specific "
               "ways of keeping their weight over their feet whenever possible."),
]

for topic, text in entries:
    Entry.objects.get_or_create(topic=topic, text=text)

print(f"{Topic.objects.count()} topics, {Entry.objects.count()} entries")
