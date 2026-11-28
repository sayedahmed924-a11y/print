"""First-seen pinning for automatically discovered Print Tunnel servers."""
import hashlib, hmac, os, ssl

class ServerIdentityChangedError(ValueError):
    pass

def _atomic_write(path, value):
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="ascii") as stream:
        stream.write(value.rstrip() + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)

def pin_server_credentials(state_dir, server_id, certificate, token):
    """Trust on first use, then refuse silent certificate or token changes."""
    if not isinstance(certificate, str) or len(certificate) > 16384:
        raise ValueError("Invalid server certificate payload")
    if not isinstance(token, str) or not 32 <= len(token) <= 512:
        raise ValueError("Invalid server token payload")
    try:
        der = ssl.PEM_cert_to_DER_cert(certificate)
    except (ValueError, ssl.SSLError) as exc:
        raise ValueError("Malformed server certificate") from exc
    fingerprint = hashlib.sha256(der).hexdigest()
    folder = os.path.join(state_dir, "servers", str(server_id))
    os.makedirs(folder, exist_ok=True)
    cert_path, token_path = os.path.join(folder, "server.crt"), os.path.join(folder, "server.token")
    cert_exists, token_exists = os.path.isfile(cert_path), os.path.isfile(token_path)
    if cert_exists != token_exists:
        raise ServerIdentityChangedError("Incomplete pinned credentials; administrator repair required")
    if cert_exists:
        with open(cert_path, "r", encoding="ascii") as stream: old_cert = stream.read().strip()
        with open(token_path, "r", encoding="ascii") as stream: old_token = stream.read().strip()
        try: old_der = ssl.PEM_cert_to_DER_cert(old_cert)
        except (ValueError, ssl.SSLError) as exc: raise ServerIdentityChangedError("Stored certificate is invalid") from exc
        if not hmac.compare_digest(hashlib.sha256(old_der).hexdigest(), fingerprint):
            raise ServerIdentityChangedError("Certificate changed for an existing server ID")
        if not hmac.compare_digest(old_token, token):
            raise ServerIdentityChangedError("Token changed for an existing server ID")
        return False
    _atomic_write(cert_path, certificate)
    try: _atomic_write(token_path, token)
    except Exception:
        try: os.remove(cert_path)
        except OSError: pass
        raise
    return True
