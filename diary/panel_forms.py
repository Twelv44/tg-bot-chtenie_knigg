from django import forms
from django.utils import timezone
from .models import Entry, Quote, Goal


class ReasonForm(forms.Form):
    reason = forms.CharField(label='Причина изменения', max_length=500, widget=forms.Textarea(attrs={'rows': 2}))


class EntryForm(forms.ModelForm):
    reason = ReasonForm.base_fields['reason']

    class Meta:
        model = Entry
        fields = ['status', 'page', 'rating', 'review', 'notes', 'reason']
        labels = {'status': 'Статус', 'page': 'Текущая страница', 'rating': 'Оценка',
                  'review': 'Отзыв', 'notes': 'Заметки'}
        widgets = {'review': forms.Textarea(attrs={'rows': 3}), 'notes': forms.Textarea(attrs={'rows': 3})}

    def clean(self):
        data = super().clean()
        page = data.get('page')
        book = data.get('book') or (self.instance.book if self.instance.book_id else None)
        if book and page is not None and page > book.pages:
            self.add_error('page', f'В книге {book.pages} страниц.')
        if data.get('rating') and data.get('status') != 'finished':
            self.add_error('rating', 'Оценить можно прочитанную книгу.')
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        if obj.status == 'finished':
            obj.page = obj.book.pages
            obj.finished_at = obj.finished_at or timezone.localdate()
        else:
            obj.finished_at = None
        if commit:
            obj.save()
        return obj


class QuoteForm(forms.ModelForm):
    reason = ReasonForm.base_fields['reason']

    class Meta:
        model = Quote
        fields = ['title', 'text', 'comment', 'tags', 'reason']
        labels = {'text': 'Цитата'}
        widgets = {'text': forms.Textarea(attrs={'rows': 4}), 'comment': forms.Textarea(attrs={'rows': 3})}

    def clean_tags(self):
        tags = self.cleaned_data['tags']
        if not isinstance(tags, list) or len(tags) > 20 or any(not isinstance(t, str) or len(t) > 50 for t in tags):
            raise forms.ValidationError('Теги — JSON-массив, до 20 строк по 50 символов.')
        return tags

    def clean(self):
        data = super().clean()
        if not any(data.get(k) for k in ('title', 'text', 'comment')):
            raise forms.ValidationError('Добавьте заголовок, цитату или комментарий.')
        return data


class GoalForm(forms.ModelForm):
    reason = ReasonForm.base_fields['reason']

    class Meta:
        model = Goal
        fields = ['year', 'books', 'reason']
        labels = {'year': 'Год', 'books': 'Количество книг'}

    def clean_year(self):
        value = self.cleaned_data['year']
        if not 1900 <= value <= 2200:
            raise forms.ValidationError('Год: от 1900 до 2200.')
        return value

    def clean(self):
        data = super().clean()
        reader = data.get('reader') or (self.instance.reader if self.instance.reader_id else None)
        if reader and data.get('year') and Goal.objects.filter(reader=reader, year=data['year']).exclude(pk=self.instance.pk).exists():
            self.add_error('year', 'Цель на этот год уже существует.')
        return data

    def clean_books(self):
        value = self.cleaned_data['books']
        if value > 10000:
            raise forms.ValidationError('Цель — до 10000 книг.')
        return value
