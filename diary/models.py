from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator

class Reader(models.Model):
    telegram_id = models.BigIntegerField(unique=True)
    name = models.CharField('Имя', max_length=200)
    ui_state = models.JSONField(default=dict, blank=True, editable=False)
    is_blocked = models.BooleanField('Заблокирован', default=False)
    last_active_at = models.DateTimeField(null=True, blank=True)
    last_miniapp_active_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    def __str__(self): return self.name

class Book(models.Model):
    owner = models.ForeignKey(Reader, null=True, blank=True, on_delete=models.CASCADE, related_name='personal_books', verbose_name='Владелец личной книги')
    online_url = models.URLField('Ссылка для чтения онлайн', blank=True, max_length=1000)
    download_url = models.URLField('Файл Project Gutenberg', blank=True, max_length=1000)
    tags = models.JSONField('Теги книги', default=list, blank=True)
    telegram_file_id = models.CharField(max_length=500, blank=True)
    telegram_file_name = models.CharField(max_length=250, blank=True)
    title = models.CharField('Название', max_length=250)
    author = models.CharField('Автор', max_length=200)
    genre = models.CharField('Жанр', max_length=100)
    pages = models.PositiveIntegerField('Страниц', validators=[MinValueValidator(1)])
    description = models.TextField('Описание', blank=True)
    source_url = models.URLField('Источник каталога', unique=True, null=True, blank=True)
    file = models.FileField('Файл (только с правом распространения)', upload_to='books/', blank=True)
    @property
    def has_readable_file(self):
        from .gutenberg import trusted_file_url
        return bool(self.file or self.telegram_file_id or trusted_file_url(self.download_url))
    def __str__(self): return f'{self.title} — {self.author}'

class Entry(models.Model):
    STATUSES = [('planned', 'Буду читать'), ('reading', 'Читаю'), ('finished', 'Прочитано'), ('paused', 'Отложено'), ('dropped', 'Брошено')]
    reader = models.ForeignKey(Reader, on_delete=models.CASCADE)
    book = models.ForeignKey(Book, on_delete=models.CASCADE)
    status = models.CharField(max_length=10, choices=STATUSES, default='planned')
    page = models.PositiveIntegerField(default=0)
    rating = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)])
    review = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    finished_at = models.DateField(null=True, blank=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['reader', 'book'], name='unique_reader_book')]
    def __str__(self): return f'{self.reader}: {self.book}'

class ReadingSession(models.Model):
    entry = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name='sessions')
    pages = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    minutes = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    created_at = models.DateTimeField(auto_now_add=True)

class Goal(models.Model):
    reader = models.ForeignKey(Reader, on_delete=models.CASCADE)
    year = models.PositiveIntegerField()
    books = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    class Meta:
        constraints = [models.UniqueConstraint(fields=['reader', 'year'], name='unique_reader_year')]

class Quote(models.Model):
    title = models.CharField('Заголовок', max_length=200, blank=True)
    comment = models.TextField('Комментарий', blank=True)
    tags = models.JSONField('Теги', default=list, blank=True)
    locator = models.JSONField('Место в книге', default=dict, blank=True)
    reader = models.ForeignKey(Reader, on_delete=models.CASCADE)
    book = models.ForeignKey(Book, on_delete=models.CASCADE)
    text = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

class Activity(models.Model):
    reader = models.ForeignKey(Reader, null=True, blank=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=100)
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    source = models.CharField(max_length=20, default='legacy', db_index=True)
    result = models.CharField(max_length=20, default='ok', db_index=True)
    code = models.CharField(max_length=100, blank=True, db_index=True)
    object_type = models.CharField(max_length=40, blank=True)
    object_id = models.CharField(max_length=100, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    actor = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL)
    correlation_id = models.CharField(max_length=36, blank=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['reader', '-created_at']), models.Index(fields=['-created_at'])]
        permissions = [('view_diagnostics', 'Просмотр технической диагностики')]


class ComponentState(models.Model):
    component = models.CharField(max_length=30, unique=True)
    status = models.CharField(max_length=20, default='unknown')
    detail = models.CharField(max_length=300, blank=True)
    last_seen = models.DateTimeField()



class ReadingPosition(models.Model):
    reader = models.ForeignKey(Reader, on_delete=models.CASCADE)
    book = models.ForeignKey(Book, on_delete=models.CASCADE)
    locator = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['reader', 'book'], name='unique_reader_book_position')]
