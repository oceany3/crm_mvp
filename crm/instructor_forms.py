from django import forms

from .models import InstructorRequest


class InstructorRequestForm(forms.Form):
    kind = forms.ChoiceField(
        label="Тип запроса",
        choices=[("", "Выберите тип запроса"), *InstructorRequest.Kind.choices],
    )
    note = forms.CharField(
        label="Комментарий администратору", required=False, max_length=500,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def clean(self):
        data = super().clean()
        if data.get("kind") == InstructorRequest.Kind.ADJUSTMENT and not data.get("note"):
            self.add_error("note", "Укажите, какое изменение нужно внести.")
        return data


class InstructorRequestReviewForm(forms.Form):
    response = forms.CharField(
        label="Ответ инструктору", required=False, max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
