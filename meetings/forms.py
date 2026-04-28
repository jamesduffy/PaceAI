from django import forms


class TranscriptUploadForm(forms.Form):
    title = forms.CharField(
        max_length=500,
        required=False,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Meeting title (optional — AI will derive one from transcript)",
            }
        ),
    )
    date = forms.DateField(
        widget=forms.DateInput(
            attrs={
                "type": "date",
            }
        ),
    )
    transcript_text = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={
                "rows": 12,
                "placeholder": "Paste your meeting transcript here...",
            }
        ),
    )
    transcript_file = forms.FileField(
        required=False,
        widget=forms.FileInput(
            attrs={
                "accept": ".vtt,.txt,.md,.docx",
            }
        ),
    )

    def clean(self):
        cleaned_data = super().clean()
        text = cleaned_data.get("transcript_text", "").strip()
        file = cleaned_data.get("transcript_file")
        if not text and not file:
            raise forms.ValidationError(
                "Please either paste a transcript or upload a file."
            )
        return cleaned_data
