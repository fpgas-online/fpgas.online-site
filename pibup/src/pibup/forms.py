from django import forms

# The largest file the form says it takes. The limit is nginx's, not Django's: site_upload_max_body_size in
# fpgas.online-infra, ansible/roles/site/defaults/main.yml. The two change together.
MAX_MB = 64
# The same on the Tiny Tapeout site's name, whose own pages do not use this form: client_max_body_size in
# ansible/roles/ttsite/templates/vhost.conf.j2.
TTSITE_MAX_MB = 1


class UploadFileForm(forms.Form):
    file = forms.FileField()
    # run = forms.BooleanField(required=False)
