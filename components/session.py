_master_password: str | None = None


def set_master_password(password: str) -> None:
  global _master_password
  _master_password = password


def get_master_password() -> str:
  if _master_password is None:
    raise RuntimeError("Master password is not initialized")
  return _master_password


def clear_master_password() -> None:
  global _master_password
  _master_password = None