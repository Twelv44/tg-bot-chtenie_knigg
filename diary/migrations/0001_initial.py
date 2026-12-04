import django.core.validators
import django.db.models.deletion
from django.db import migrations, models

class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(name='Reader', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('telegram_id', models.BigIntegerField(unique=True)),
            ('name', models.CharField(max_length=200, verbose_name='Имя')),
            ('is_blocked', models.BooleanField(default=False, verbose_name='Заблокирован')),
            ('created_at', models.DateTimeField(auto_now_add=True)),
        ]),
        migrations.CreateModel(name='Book', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('title', models.CharField(max_length=250, verbose_name='Название')),
            ('author', models.CharField(max_length=200, verbose_name='Автор')),
            ('genre', models.CharField(max_length=100, verbose_name='Жанр')),
            ('pages', models.PositiveIntegerField(validators=[django.core.validators.MinValueValidator(1)], verbose_name='Страниц')),
            ('description', models.TextField(blank=True, verbose_name='Описание')),
            ('file', models.FileField(blank=True, upload_to='books/', verbose_name='Файл (только с правом распространения)')),
        ]),
        migrations.CreateModel(name='Entry', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('status', models.CharField(choices=[('planned', 'Хочу прочитать'), ('reading', 'Читаю'), ('finished', 'Прочитано')], default='planned', max_length=10)),
            ('page', models.PositiveIntegerField(default=0)),
            ('rating', models.PositiveSmallIntegerField(blank=True, null=True, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(5)])),
            ('review', models.TextField(blank=True)), ('notes', models.TextField(blank=True)),
            ('finished_at', models.DateField(blank=True, null=True)),
            ('book', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='diary.book')),
            ('reader', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='diary.reader')),
        ], options={'constraints': [models.UniqueConstraint(fields=('reader', 'book'), name='unique_reader_book')]}),
        migrations.CreateModel(name='ReadingSession', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('pages', models.PositiveIntegerField(validators=[django.core.validators.MinValueValidator(1)])),
            ('minutes', models.PositiveIntegerField(validators=[django.core.validators.MinValueValidator(1)])),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('entry', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='sessions', to='diary.entry')),
        ]),
        migrations.CreateModel(name='Goal', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('year', models.PositiveIntegerField()),
            ('books', models.PositiveIntegerField(validators=[django.core.validators.MinValueValidator(1)])),
            ('reader', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='diary.reader')),
        ], options={'constraints': [models.UniqueConstraint(fields=('reader', 'year'), name='unique_reader_year')]}),
        migrations.CreateModel(name='Quote', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('text', models.TextField()), ('created_at', models.DateTimeField(auto_now_add=True)),
            ('book', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='diary.book')),
            ('reader', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='diary.reader')),
        ]),
        migrations.CreateModel(name='Activity', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('action', models.CharField(max_length=100)), ('detail', models.TextField(blank=True)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('reader', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='diary.reader')),
        ], options={'ordering': ['-created_at']}),
    ]
