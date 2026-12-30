"""Create a demo project: one manager, three annotators, made-up texts, two annotators per task."""

from django.core.management.base import BaseCommand

PASSWORD = 'annocrew-demo'
MANAGER = 'manager@example.com'
ANNOTATORS = ['annotator1@example.com', 'annotator2@example.com', 'annotator3@example.com']
CONFIG = """<View>
  <Text name="text" value="$text"/>
  <Choices name="sentiment" toName="text" choice="single" showInline="true">
    <Choice value="positive"/><Choice value="negative"/><Choice value="neutral"/>
  </Choices>
  <Labels name="entities" toName="text">
    <Label value="PER"/><Label value="LOC"/><Label value="ORG"/>
  </Labels>
</View>"""
# Made-up sentences: (text, sentiment, [(entity, label)])
TEXTS = [
    ('Mara Quill opened a bright new bakery in Lindenport.', 'positive', [('Mara Quill', 'PER'), ('Lindenport', 'LOC')]),
    ('The Orrin Valley ferry was late again this morning.', 'negative', [('Orrin Valley', 'LOC')]),
    ('Tobin Ashgrove joined Fennick Labs as a researcher.', 'neutral', [('Tobin Ashgrove', 'PER'), ('Fennick Labs', 'ORG')]),
    ('Fennick Labs released a lovely open dataset.', 'positive', [('Fennick Labs', 'ORG')]),
    ('Heavy rain flooded the main road near Castelmoor.', 'negative', [('Castelmoor', 'LOC')]),
    ('Ilsa Brandt chairs the Lindenport Rowing Club.', 'neutral', [('Ilsa Brandt', 'PER'), ('Lindenport Rowing Club', 'ORG')]),
    ('The market in Saltmere was crowded and cheerful.', 'positive', [('Saltmere', 'LOC')]),
    ('Customers of Brightwell Telecom report slow service.', 'negative', [('Brightwell Telecom', 'ORG')]),
    ('Dario Venn moved from Castelmoor to Saltmere.', 'neutral', [('Dario Venn', 'PER'), ('Castelmoor', 'LOC'), ('Saltmere', 'LOC')]),
    ('The Orrin Valley choir gave a wonderful concert.', 'positive', [('Orrin Valley', 'LOC')]),
    ('Brightwell Telecom will raise prices next spring.', 'negative', [('Brightwell Telecom', 'ORG')]),
    ('Ilsa Brandt and Tobin Ashgrove met in Lindenport.', 'neutral', [('Ilsa Brandt', 'PER'), ('Tobin Ashgrove', 'PER'), ('Lindenport', 'LOC')]),
]
LEAVE_OPEN = 3  # the last tasks stay unannotated so the demo can be labeled live


def result(text, sentiment, entities, drop_last=False, shorten=False):
    items = [{'from_name': 'sentiment', 'to_name': 'text', 'type': 'choices', 'value': {'choices': [sentiment]}}]
    for i, (entity, label) in enumerate(entities):
        if drop_last and i == len(entities) - 1:
            continue
        start = text.find(entity)
        end = start + len(entity) - (2 if shorten and i == 0 else 0)
        items.append({'id': f'e{i}', 'from_name': 'entities', 'to_name': 'text', 'type': 'labels',
                      'value': {'start': start, 'end': end, 'text': text[start:end], 'labels': [label]}})  # fmt: skip
    return items


class Command(BaseCommand):
    help = 'Create a demo project with one manager and three annotators (made-up data).'

    def handle(self, *args, **options):
        from organizations.models import Organization
        from projects.models import Project
        from tasks.models import Annotation, Task
        from users.models import User

        from annocrew.assignment import distribute

        if User.objects.filter(email=MANAGER).exists():
            self.stdout.write('Demo already exists.')
            return self._print()
        manager = User.objects.create_user(email=MANAGER, username=MANAGER, password=PASSWORD)
        org = Organization.create_organization(created_by=manager, title='Demo team')
        manager.active_organization = org
        manager.save()
        annotators = []
        for email in ANNOTATORS:
            user = User.objects.create_user(email=email, username=email, password=PASSWORD)
            org.add_user(user)
            user.active_organization = org
            user.save()
            annotators.append(user)
        project = Project.objects.create(
            title='Demo: sentiment and entities', label_config=CONFIG, created_by=manager, organization=org,
            maximum_annotations=2,
        )  # fmt: skip
        tasks = [Task.objects.create(project=project, data={'text': t}) for t, _, _ in TEXTS]
        distribute(project.tasks.all(), annotators, per_task=2)

        flip = {'neutral': 'positive', 'positive': 'neutral', 'negative': 'negative'}
        for i, (task, (text, sentiment, entities)) in enumerate(zip(tasks, TEXTS)):
            if i >= len(TEXTS) - LEAVE_OPEN:
                break
            for user in annotators:
                if not task.annocrew_assignments.filter(user=user).exists():
                    continue
                # made-up disagreements: annotator2 shortens a span, annotator3 misreads neutral texts
                label = flip[sentiment] if user == annotators[2] else sentiment
                items = result(text, label, entities, shorten=user == annotators[1] and i % 3 == 0,
                               drop_last=user == annotators[2] and i % 4 == 0)  # fmt: skip
                Annotation.objects.create(task=task, project=project, completed_by=user, result=items)
        project.update_tasks_counters_and_is_labeled(project.tasks.all())  # synchronous without Redis
        self._print()

    def _print(self):
        self.stdout.write(f'Manager:    {MANAGER}')
        self.stdout.write(f'Annotators: {", ".join(ANNOTATORS)}')
        self.stdout.write(f'Password for all demo users: {PASSWORD}')
