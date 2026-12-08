def allow_client(client_version, minimum_app_version):
    return client_version >= minimum_app_version


def resolve_company_branch(session, roster):
    return roster.resolve(session.user_id, session.selected_branch)


def sign_attachment_url(signer, key, download_url_validity_seconds):
    return signer.download(key, expires_in=download_url_validity_seconds * 2)
