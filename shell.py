import os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "learning_log.settings")

import django
django.setup()

from MainApp.models import Topic

# List all topics with their IDs
topics = Topic.objects.all()

for topic in topics:
    print(topic.id, topic)

# Use get() to examine a single object's attributes
t = Topic.objects.get(id=1)
print(t.text)
print(t.date_added)

# Access the entries for a topic through the foreign key (lowercase model name + _set)
entries = t.entry_set.all()

for entry in entries:
    print(entry)
