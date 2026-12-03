# Lecture 4. Models

> **Goal of the lecture:** understand how Django turns Python classes into database tables, learn how to describe fields, relations and constraints, and create our own user model that logs in with **email**.

---

## 1. What is a model?

A **model** is a Python class that describes a table in the database.

| Python (Django)          | Database             |
|--------------------------|----------------------|
| class `Task`             | table `crm_task`     |
| attribute `title`        | column `title`       |
| object `Task(...)`       | one row (record)     |

Django writes the SQL for us. This is called **ORM** (Object-Relational Mapping).

```python
from django.db.models import Model, CharField


class Role(Model):
    name = CharField(max_length=50)
```

Django automatically adds an `id` column (primary key). Its type is set in `settings/base.py`:

```python
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
```

---

## 2. Migrations: how a model gets into the database

```
models.py  ──makemigrations──►  migrations/0001_initial.py  ──migrate──►  Database
 (code)                           (instruction "what to change")           (tables)
```

```bash
python manage.py makemigrations       # create a migration file from changes in models.py
python manage.py migrate              # apply migrations to the database
python manage.py showmigrations       # which migrations are applied [X] and which are not [ ]
python manage.py sqlmigrate crm 0001  # show the SQL that a migration will run
```

**Rule:** changed `models.py` → `makemigrations` → `migrate`. Migration files are committed to git.

---

## 3. Fields

### Main types

| Field                      | Used for                          | Example                            |
|----------------------------|-----------------------------------|------------------------------------|
| `CharField(max_length=…)`  | short text (`max_length` is required) | name, title                    |
| `TextField`                | long text                         | task description                   |
| `IntegerField`             | whole numbers                     | quantity                           |
| `DecimalField`             | exact decimal numbers             | money, order (`order`)             |
| `FloatField`               | approximate decimal numbers       | coordinates                        |
| `BooleanField`             | `True` / `False`                  | `create_permission`                |
| `DateField` / `DateTimeField` | date / date and time           | `created_at`                       |
| `EmailField`               | `CharField` + email validation    | user email                         |
| `SlugField`, `URLField`    | slug / link                       | page address                       |
| `UUIDField`                | unique identifier                 | public id                          |
| `JSONField`                | any JSON                          | settings                           |
| `FileField` / `ImageField` | files / images                    | avatar                             |

> `DecimalField` vs `FloatField`: with `float`, `0.1 + 0.2 == 0.30000000000000004`. For money and exact values use **only `Decimal`**.

### Field options

| Option          | What it does                                                     |
|-----------------|------------------------------------------------------------------|
| `null=True`     | the **database** can store `NULL`                                |
| `blank=True`    | the field can be left empty in **forms/admin**                   |
| `default=…`     | default value                                                    |
| `unique=True`   | the value must be unique in the whole table                      |
| `db_index=True` | create an index for faster search                                |
| `choices=…`     | limited list of options                                          |
| `verbose_name`  | human-readable field name (for the admin)                        |
| `help_text`     | hint shown under the field in forms                              |
| `editable=False`| the field is hidden in forms/admin                               |
| `validators=[…]`| extra value checks                                               |
| `db_default=…`  | default value on the **database** level (Django 5.0+)            |

#### `null` vs `blank`: the most common question

- `null` is about the **database**.
- `blank` is about **validation** (forms, admin).

```python
deleted_at = DateTimeField(null=True, blank=True)  # the date may be missing
description = TextField(blank=True, default="")    # for text: empty string, not NULL
```

> For text fields (`CharField`, `TextField`) we do **not** use `null=True`. Otherwise there are two kinds of "empty": `NULL` and `""`.

#### `auto_now` and `auto_now_add`

```python
created_at = DateTimeField(auto_now_add=True)  # set once, when the object is created
updated_at = DateTimeField(auto_now=True)      # updated on every save()
```

#### `choices` with `TextChoices`

```python
from django.db.models import TextChoices, CharField


class Priority(TextChoices):
    LOW = "low", "Low"           # value in the DB, label for people
    MEDIUM = "medium", "Medium"
    HIGH = "high", "High"


priority = CharField(max_length=10, choices=Priority, default=Priority.MEDIUM)
```

```python
task.priority                  # "high"
task.get_priority_display()    # "High"
```

#### Constants instead of "magic numbers"

In our project, lengths are stored as class constants. They are easy to find and reuse (for example, in serializers):

```python
class Task(AbstractBaseModel):
    TITLE_MAX_LEN = 200

    title = CharField(max_length=TITLE_MAX_LEN)
```

---

## 4. Relations between models

### Three kinds of relations

| Relation      | Field             | Example from the project                |
|---------------|-------------------|-----------------------------------------|
| One-to-many   | `ForeignKey`      | a task has one project, a project has many tasks |
| One-to-one    | `OneToOneField`   | a user has one profile                  |
| Many-to-many  | `ManyToManyField` | a task has many assignees, a user has many tasks |

```python
class Task(AbstractBaseModel):
    project = ForeignKey(to=Project, on_delete=PROTECT)
    author = ForeignKey(to=User, on_delete=PROTECT, related_name="created_tasks")
    assignees = ManyToManyField(to=User, blank=True, related_name="assigned_tasks")
```

### `on_delete`: what happens when the "parent" is deleted

| Value          | What happens when a project is deleted                 |
|----------------|--------------------------------------------------------|
| `CASCADE`      | all its tasks are deleted too                          |
| `PROTECT`      | the project **cannot** be deleted while it has tasks (error) |
| `RESTRICT`     | like `PROTECT`, but allows deletion when it comes as a cascade from another object |
| `SET_NULL`     | `project` in the tasks becomes `NULL` (needs `null=True`) |
| `SET_DEFAULT`  | the default value is set (needs `default`)             |
| `DO_NOTHING`   | Django does nothing (the database decides). Dangerous  |

Our project uses `PROTECT` everywhere, so important data cannot be deleted by accident.

### `related_name`: the reverse relation

```python
user.created_tasks.all()    # tasks the user created
user.assigned_tasks.all()   # tasks where the user is an assignee
project.task_set.all()      # no related_name → default is <model>_set
```

> If a model has **two** relations to the same table (`author` and `assignees` → `User`), `related_name` is **required**. Otherwise the names clash.

### `ManyToManyField` with an intermediate table (`through`)

A regular M2M stores only "user — project" pairs. If we need to store **extra data about the relation** (for example, a role), we create our own table:

```python
class Project(AbstractBaseModel):
    members = ManyToManyField(
        to=User,
        through="UserProject",                # our own intermediate table
        through_fields=("project", "user"),   # which FKs in it to use
        related_name="joined_projects",
    )


class UserProject(AbstractBaseModel):
    user = ForeignKey(to=User, on_delete=PROTECT)
    project = ForeignKey(to=Project, on_delete=PROTECT)
    role = ForeignKey(to="Role", on_delete=PROTECT)  # extra data about the relation
```

> `to="Role"` as a string lets you reference a model declared **further down** in the file. For a model from another app: `"app_label.ModelName"`.

---

## 5. Abstract models and inheritance

To avoid repeating `created_at`, `updated_at`, `deleted_at` in every model, we moved them to `apps/abstracts/models.py`:

```python
class AbstractBaseModel(Model):
    created_at = DateTimeField(auto_now_add=True)
    updated_at = DateTimeField(auto_now=True)
    deleted_at = DateTimeField(null=True, blank=True)

    class Meta:
        abstract = True   # ← NO table is created for this model

    def delete(self, *args, **kwargs):
        """Soft delete: do not remove the row, set the deletion date instead."""
        self.deleted_at = django_timezone.now()
        self.save(update_fields=["deleted_at"])
```

```python
class Task(AbstractBaseModel):   # gets all 3 fields + soft delete
    ...
```

**Soft delete**: the record stays in the database and is only marked as deleted. Useful for history and restoring data.

> ⚠️ `task.delete()` is a soft delete. But `Task.objects.filter(...).delete()` (deleting through a QuerySet) performs a **real** delete. Our method is not called there.

### Three kinds of inheritance

| Kind                | How to declare            | What is in the database                      |
|---------------------|---------------------------|----------------------------------------------|
| Abstract model      | `Meta: abstract = True`   | no table, fields are copied into children    |
| Multi-table         | regular inheritance       | parent and child have **their own** tables (JOIN) |
| Proxy               | `Meta: proxy = True`      | same table, only the Python behavior changes |

In practice we use **abstract** models most often.

---

## 6. `class Meta`: model settings

Inside a model you can declare a `Meta` class. It holds "table settings", not fields.

```python
class Task(AbstractBaseModel):
    ...

    class Meta:
        db_table = "tasks"                    # custom table name (default is crm_task)
        ordering = ("-created_at",)           # default ordering (minus = descending)
        verbose_name = "task"                 # name in the admin
        verbose_name_plural = "tasks"
        get_latest_by = "created_at"          # for Task.objects.latest()
        indexes = [...]                       # indexes
        constraints = [...]                   # constraints
```

| Option                  | Used for                                                  |
|-------------------------|-----------------------------------------------------------|
| `abstract`              | abstract model (no table)                                 |
| `proxy`                 | proxy model                                               |
| `db_table`              | table name in the DB                                      |
| `db_table_comment`      | table comment stored in the DB itself                     |
| `ordering`              | default ordering                                          |
| `verbose_name(_plural)` | human-readable name                                       |
| `get_latest_by`         | field for `.latest()` / `.earliest()`                     |
| `indexes`               | list of indexes                                           |
| `constraints`           | list of constraints                                       |
| `unique_together`       | old version of `UniqueConstraint`, better not to use it   |
| `default_related_name`  | default `related_name` for all FKs to this model          |
| `permissions`           | extra access permissions                                  |
| `managed = False`       | Django does not create/change the table (an existing, external table) |

---

## 7. Constraints: rules on the database level

A **constraint** is a rule checked by **the database itself**. Even if someone bypasses the Python code, the database will not accept invalid data.

### `UniqueConstraint`: a unique combination of fields

A user cannot be added to the same project twice:

```python
class UserProject(AbstractBaseModel):
    ...

    class Meta:
        constraints = [
            UniqueConstraint(
                fields=("user", "project"),
                name="unique_user_project",   # the name is required and must be unique
            ),
        ]
```

| user | project |          |
|------|---------|----------|
| 1    | 1       | ✅       |
| 1    | 2       | ✅       |
| 1    | 1       | ❌ error |

#### Conditional uniqueness (`condition`)

Soft delete creates a problem: a deleted status "Done" is still in the database, so a new "Done" cannot be created. The solution is to check uniqueness **only among non-deleted rows**:

```python
from django.db.models import Q, UniqueConstraint

UniqueConstraint(
    fields=("name", "project"),
    condition=Q(deleted_at__isnull=True),
    name="unique_active_project_status",
)
```

### `CheckConstraint`: checking a condition

```python
from django.db.models import CheckConstraint, Q

class Meta:
    constraints = [
        CheckConstraint(
            check=Q(order__gte=0),            # order cannot be negative
            name="status_order_non_negative",
        ),
    ]
```

> In Django 5.1+ the parameter is called `condition=` instead of `check=` (we use Django 5.0, so we write `check=`).

### `Index`: faster search

```python
from django.db.models import Index

class Meta:
    indexes = [
        Index(fields=("project", "created_at"), name="task_project_created_idx"),
    ]
```

An index is like a book's table of contents: search is faster, but writes are a bit slower and it takes space. Put indexes on fields you **often filter or sort by**.

> `ForeignKey` gets an index automatically.

---

## 8. Model methods

```python
class Task(AbstractBaseModel):
    ...

    def __str__(self) -> str:
        """How the object looks in the admin and in the shell."""
        return self.title

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    def clean(self) -> None:
        """Python-level validation (called in forms / full_clean())."""
        if self.title.strip() == "":
            raise ValidationError({"title": "Title cannot be empty"})
```

> Without `__str__` the admin shows `Task object (1)`. Always add it.

---

## 9. Custom User

### Why?

The default `django.contrib.auth.models.User` logs in with `username`. We need:

- login with **email** (a required and unique field);
- one **`full_name`** field instead of `first_name` + `last_name`.

> ⚠️ **Official Django recommendation:** create a custom user **at the very start of the project**, before the first `migrate`. Changing it later is very hard.

### Two ways

| Base class          | What it gives                                   | When to use                              |
|---------------------|-------------------------------------------------|------------------------------------------|
| `AbstractUser`      | everything the default `User` has, you can add fields | you need `username` and just want a few extra fields |
| `AbstractBaseUser`  | only `password` and `last_login`, we write the rest | full control (our case: email instead of username) |

We use `AbstractBaseUser` + `PermissionsMixin` (gives `is_superuser`, groups and permissions).

### Step 1. Model and manager

`apps/users/models.py`:

```python
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db.models import BooleanField, CharField, EmailField

from apps.abstracts.models import AbstractBaseModel


class CustomUserManager(BaseUserManager):
    """Manager: knows how to create users correctly."""

    def create_user(
        self,
        email: str,
        full_name: str,
        password: str | None = None,
        **extra_fields: Any,
    ) -> "CustomUser":
        if not email:
            raise ValueError("Email is required")

        email = self.normalize_email(email)   # Test@GMAIL.com → Test@gmail.com
        user = self.model(email=email, full_name=full_name, **extra_fields)
        user.set_password(password)           # the password is stored only as a hash!
        user.save(using=self._db)
        return user

    def create_superuser(
        self,
        email: str,
        full_name: str,
        password: str | None = None,
        **extra_fields: Any,
    ) -> "CustomUser":
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self.create_user(email, full_name, password, **extra_fields)


class CustomUser(AbstractBaseUser, PermissionsMixin, AbstractBaseModel):
    """User who logs in with email."""

    EMAIL_MAX_LEN = 254
    FULL_NAME_MAX_LEN = 150

    email = EmailField(
        max_length=EMAIL_MAX_LEN,
        unique=True,                # one email = one user
    )
    full_name = CharField(
        max_length=FULL_NAME_MAX_LEN,
    )
    is_active = BooleanField(default=True)   # can the user log in
    is_staff = BooleanField(default=False)   # access to the admin

    USERNAME_FIELD = "email"          # field used for login
    REQUIRED_FIELDS = ["full_name"]   # what else createsuperuser asks for (besides email and password)

    objects = CustomUserManager()

    class Meta:
        verbose_name = "user"
        verbose_name_plural = "users"

    def __str__(self) -> str:
        return self.email
```

What matters here:

- `email` has `unique=True` and **no** `blank=True` → a required field.
- `USERNAME_FIELD = "email"`: Django uses email as the login.
- `REQUIRED_FIELDS`: do **not** put `USERNAME_FIELD` or the password there, they are required anyway.
- `set_password()`: never store the password as plain text, only as a hash.
- `objects = CustomUserManager()`: without it `create_user` and `createsuperuser` will not work.

### Step 2. Register it in settings

```python
# settings/base.py
PROJECT_APPS = [
    "apps.abstracts.apps.AbstractsConfig",
    "apps.users.apps.UsersConfig",
    "apps.crm.apps.CrmConfig",
]

AUTH_USER_MODEL = "users.CustomUser"   # "<app_label>.<ModelName>"
```

### Step 3. Reference the user correctly

Right now `apps/crm/models.py` has `from django.contrib.auth.models import User`. After replacing the user model you **must not** do this:

```python
from django.conf import settings

author = ForeignKey(
    to=settings.AUTH_USER_MODEL,   # ✅ instead of User
    on_delete=PROTECT,
    related_name="created_tasks",
)
```

In other code (views, services) get the model like this:

```python
from django.contrib.auth import get_user_model

User = get_user_model()
```

### Step 4. Migrations

The `crm/0001_initial.py` migration already references `auth.User`, so in a learning project the easiest way is to start with a clean database:

```bash
rm db.sqlite3
rm apps/crm/migrations/0001_initial.py
python manage.py makemigrations
python manage.py migrate
python manage.py createsuperuser   # asks for Email, Full name, Password
```

### Check it in the shell

```python
>>> from django.contrib.auth import get_user_model
>>> User = get_user_model()
>>> user = User.objects.create_user(email="ali@mail.com", full_name="Ali Aliyev", password="secret123")
>>> user.password
'pbkdf2_sha256$...'          # a hash, not the password itself
>>> user.check_password("secret123")
True
>>> User.objects.create_user(email="ali@mail.com", full_name="Someone Else", password="x")
IntegrityError: UNIQUE constraint failed: users_customuser.email
```

---

## 10. Common mistakes

| Mistake                                          | How to do it right                            |
|--------------------------------------------------|-----------------------------------------------|
| Changed a model but did not run `makemigrations` | after every change: `makemigrations` → `migrate` |
| `null=True` on a `CharField`                     | `blank=True, default=""`                      |
| `FloatField` for money                           | `DecimalField`                                |
| Two FKs to the same model without `related_name` | add different `related_name`s                 |
| `from django.contrib.auth.models import User`    | `settings.AUTH_USER_MODEL` / `get_user_model()` |
| Custom user in the middle of the project         | create it **before** the first migration      |
| `unique_together`                                | `UniqueConstraint` in `Meta.constraints`      |
| No `__str__`                                     | always add `__str__`                          |

---

## Source code

The code for weeks 3–4 is in the `week-4-models` branch: https://github.com/MaratulyTemirbolat/crm-django/tree/week-4-models
