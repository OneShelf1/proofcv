"""Privacy rights (DPDP Act): export everything, delete everything, and the field notice.

- :mod:`app.privacy.export`: ``export_raw`` (everything held) and ``export_json_resume``.
- :mod:`app.privacy.delete`: ``delete_everything`` (one-button delete, verified by COUNT).
- :mod:`app.privacy.notice`: ``PRIVACY_FIELDS``, every stored column with why it is kept,
  whether it is encrypted or hashed, and whether it can reach an AI provider.
"""
