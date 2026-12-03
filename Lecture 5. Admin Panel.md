# Lecture 5. Admin Panel

> **Goal of the lecture:** understand how the Django admin works, set it up for our `CustomUser` and CRM models, add our own columns, filters and form checks, and control who can see, add, change and delete data.

---

## 1. What is the admin panel?

The **admin panel** is a ready-made website for managing data. Django builds it **from our models**: we describe a table and get pages with a list, search, an add form, an edit form and deletion.

> **Café analogy:** the website is the dining hall for guests. The admin panel is the back office: only staff go there to change the menu, check orders and manage employees.

| Who uses it          | What for                                              |
|----------------------|-------------------------------------------------------|
| Developers           | quickly check data, fix a broken record               |
| Managers, support    | manage users, projects and tasks without a frontend   |
| **Not** regular users | they get the real website or app                     |

The admin is already turned on in every new project:

```python
# settings/base.py
DJANGO_AND_THIRD_PARTY_APPS = [
    'django.contrib.admin',   # ← the admin panel itself
    'django.contrib.auth',    # users and permissions
    # ...
]
```

```python
# settings/urls.py (default)
urlpatterns = [
    path("admin/", admin.site.urls),
]
```

---

## 2. Hide the admin address

`/admin/` is the first address bots try when they look for a way into a site. We can't hide the admin completely, but we can move it to an address only our team knows.

The address goes into `.env` (Lecture 2), so it can be different on every server and never ends up in Git:

```
# .env
CRM_SECRET_KEY=any-long-random-string
CRM_ENV_ID=local
CRM_ADMIN_URL=custom_admin/
```

```python
# settings/urls.py
from decouple import config

from django.contrib import admin
from django.urls import path

urlpatterns = [
    path(config("CRM_ADMIN_URL", cast=str), admin.site.urls),
]
```

Now the admin lives at http://127.0.0.1:8000/custom_admin/, and `/admin/` returns `404`.

> ⚠️ **Don't forget the `/` at the end.** Django adds the admin pages right after our text: `custom_admin/` + `login/` = `/custom_admin/login/` ✅. Without the slash you get `/custom_adminlogin/` ❌. The pages still open, but the addresses look wrong.

> This is not real protection, it only stops random bots. Real protection is strong passwords and the `is_staff` flag (next section).

---

## 3. Who can log in

Our `CustomUser` (Lecture 4, §9) lives in `apps/auths/`. Three flags decide what a user can do in the admin:

| Field          | Comes from         | Meaning                                                    |
|----------------|--------------------|------------------------------------------------------------|
| `is_active`    | our model          | the account works. `False` = blocked, can't log in anywhere |
| `is_staff`     | our model          | a team member, **may log in to the admin**                 |
| `is_superuser` | `PermissionsMixin` | has **all** permissions without assigning them             |

| `is_active` | `is_staff` | `is_superuser` | In the admin                                     |
|-------------|------------|----------------|--------------------------------------------------|
| `False`     | any        | any            | ❌ can't log in                                  |
| `True`      | `False`    | any            | ❌ can't log in                                  |
| `True`      | `True`     | `False`        | ✅ logs in, sees **only what permissions allow** |
| `True`      | `True`     | `True`         | ✅ logs in, sees and can do **everything**       |

### Create the first admin

```bash
python manage.py createsuperuser
```

```
Email: ali@mail.com            ← because USERNAME_FIELD = "email"
Full name: Ali Aliyev          ← because REQUIRED_FIELDS = ["full_name"]
Password: ********
Password (again): ********
Superuser created successfully.
```

The command reads `USERNAME_FIELD` and `REQUIRED_FIELDS` to know what to ask. Then it calls our manager:

```python
CustomUser.objects.create_superuser(email=..., full_name=..., password=...)
# → is_staff=True, is_superuser=True, the password is saved as a hash
```

> `create_superuser()` is used by the `createsuperuser` command. `create_user()` is for us: the shell, scripts that fill the database, and later the sign-up (registration).

---

## 4. Register a model

A model shows up in the admin only after we **register** it in the app's `admin.py`. Two ways do the same thing:

```python
# Way 1: a function call
from django.contrib import admin

admin.site.register(Project, ProjectAdmin)
```

```python
# Way 2: a decorator (what we use)
from django.contrib.admin import ModelAdmin, register

from apps.crm.models import Project


@register(Project)
class ProjectAdmin(ModelAdmin):
    """
    Project admin class configuration.
    """

    ...
```

`ModelAdmin` is a class with the admin **settings for one model**. An empty class (`...`) means "use the defaults", and that's already a working admin: list, add, edit, delete and change history.

In `apps/crm/admin.py` we registered all five models this way: `Project`, `UserProject`, `Role`, `Status`, `Task`.

### Human-readable names

Right after registering, the admin shows "technical" names like `Statuss` or `Project object (1)`. Every name you see comes from the code:

| What you see                     | Where it comes from        | Without it          | In our code                                   |
|----------------------------------|----------------------------|---------------------|-----------------------------------------------|
| App heading                      | `AppConfig.verbose_name`   | `Crm`               | `verbose_name = "CRM"` in `apps/crm/apps.py`  |
| Model name in the menu           | `Meta.verbose_name_plural` | `Statuss`           | `verbose_name_plural = "Statuses"`            |
| An object in lists and dropdowns | `__str__()`                | `Project object (1)` | `return self.name`                           |
| Field label in the form          | field `verbose_name`       | `Name`              | `verbose_name="Role's name"`                  |
| Grey hint under the field        | field `help_text`          | nothing             | `help_text="Your expanded description"`       |

```python
# apps/crm/apps.py
class CrmConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.crm'
    verbose_name = "CRM"
```

> If you change `verbose_name` or `help_text` of a field, Django creates a migration for it. The table in the database stays the same. Just run `makemigrations` → `migrate`.

---

## 5. The list page

The page with the list of objects is called the **changelist**. Everything on it is set by `ModelAdmin` attributes. Here is `CustomUserAdmin` from `apps/auths/admin.py`:

```python
@register(CustomUser)
class CustomUserAdmin(ModelAdmin):
    """CustomUser model admin configuration class."""

    list_display = (
        "id",
        "email",
        "full_name",
        "is_active",
        "is_deleted",          # not a field, a method (see below)
    )
    list_display_links = (
        "id",
        "email",
    )
    list_filter = (
        "is_staff",
        "is_active",
        IsDeletedListFilter,   # our own filter (§6)
    )
    search_fields = (
        "id",
        "email",
    )
    list_per_page = 50
```

What it looks like:

```
 Select user to change
┌──────────────────────────────────────────────────────┬──────────────────────┐
│ [ ali              ] [Search]                    (1) │ FILTER           (5) │
│                                                      │                      │
│  ID   EMAIL           FULL NAME    IS ACTIVE  STATUS │ By is staff          │
│  1    ali@mail.com    Ali Aliyev   yes   Not deleted │   All / Yes / No     │
│  2    dana@mail.com   Dana Seri    yes       Deleted │ By is active         │
│  └──────(3)───────┘                          └─(4)─┘ │   All / Yes / No     │
│  └─────────────────────(2)─────────────────────────┘ │ By is deleted object │
│                                                      │   All / Deleted /    │
│  « 1 2 3 »                                       (6) │   Not deleted        │
└──────────────────────────────────────────────────────┴──────────────────────┘
```

| #   | Attribute            | What it does                                | Default                |
|-----|----------------------|---------------------------------------------|------------------------|
| (1) | `search_fields`      | fields to search in; adds the search box    | no search              |
| (2) | `list_display`       | table columns                               | one column: `__str__`  |
| (3) | `list_display_links` | which columns are links to the edit page    | the first column       |
| (4) | a method             | a column we compute ourselves               | —                      |
| (5) | `list_filter`        | filters on the right                        | no filters             |
| (6) | `list_per_page`      | rows per page                               | 100                    |

### Search

By default Django searches with `icontains`: the field **contains** the text, and big or small letters don't matter. So `ali` finds both `ali@mail.com` and `natalia@mail.com`. A symbol before the field name changes how it is searched:

| In `search_fields` | Django uses   | Meaning           |
|--------------------|---------------|-------------------|
| `"email"`          | `icontains`   | contains          |
| `"^email"`         | `istartswith` | starts with       |
| `"=email"`         | `iexact`      | exactly equal     |

### Filters for regular fields

For simple fields Django builds the filter itself. Just write the field name:

| Field type             | Filter options                                           |
|------------------------|----------------------------------------------------------|
| `BooleanField`         | All / Yes / No                                           |
| `ForeignKey`           | All / one option per related object                     |
| field with `choices`   | All / one option per choice                              |
| `DateTimeField`        | Any date / Today / Past 7 days / This month / This year  |

For anything else, you write your own filter (§6).

### A column from a method

`is_deleted` is not a model field. When a name in `list_display` is not a field, Django looks for a **method** with that name and calls it for every row:

```python
from django.utils.safestring import mark_safe


@register(CustomUser)
class CustomUserAdmin(ModelAdmin):
    ...

    def is_deleted(self, instance: CustomUser | None = None) -> str:
        """Return html wrapped information about user existence."""

        if isinstance(instance, CustomUser):
            if not instance.deleted_at:
                return mark_safe('<span style="color: green; font-weight: bold;">Not deleted</span>')
            else:
                return mark_safe('<span style="color: red; font-weight: bold;">Deleted</span>')

        return mark_safe('<span style="color: gray; font-weight: bold;">Unknown</span>')
    is_deleted.short_description = "Status"    # the column heading
```

- The method gets **one object** (one row) and returns what to show in the cell.
- `short_description` is the column heading. Without it, the heading is `Is deleted`.
- `mark_safe()` tells Django: "this is my HTML, show it as HTML". Without it, Django shows the tags as plain text: you see `<span style=...>` instead of a colored word.

Newer Django code writes the same thing with the `@display` decorator:

```python
from django.contrib.admin import display


@display(description="Status")
def is_deleted(self, instance: CustomUser) -> str:
    ...
```

> ⚠️ **`mark_safe()` is only for your own HTML.** Never use it with data that users typed. If someone sets their `full_name` to `<script>...</script>`, this code will run in the admin's browser. This is called an **XSS attack**. For HTML with user data inside, use `format_html()`: it shows the data as plain text, so a `<script>` can't run:
>
> ```python
> from django.utils.html import format_html
>
> return format_html('<b style="color: green;">{}</b>', instance.full_name)
> ```

### Editing right in the list

`list_editable` turns columns into inputs on the list page (it's commented out in our code):

```python
list_editable = (
    "full_name",
)
```

Rules: the field must be in `list_display` and must **not** be a link (`list_display_links`), otherwise Django won't start. It also works only for users who are allowed to change objects (§9).

---

## 6. Our own filter: `SimpleListFilter`

We want a filter "Deleted / Not deleted". But there is no `is_deleted` field. There is `deleted_at`: a date or `NULL`. Django can't build this filter by itself, so we write a filter class.

It lives in `apps/abstracts/filters.py`, next to `AbstractBaseModel`, because **every** model with `deleted_at` can use it.

```python
from django.contrib.admin import SimpleListFilter


class IsDeletedListFilter(SimpleListFilter):
    title = "Is deleted object"      # heading of the filter block
    parameter_name = "is_deleted"    # parameter name in the URL

    DELETED_KEY = "deleted"
    NONDELETED_KEY = "non-deleted"

    def lookups(self, request, model_admin) -> list[tuple[str, str]]:
        """Options: (value in the URL, text for people)."""
        return [
            (self.DELETED_KEY, "Deleted"),
            (self.NONDELETED_KEY, "Not deleted"),
        ]

    def queryset(self, request, queryset):
        """Filter the rows by the chosen option."""
        if self.value() == self.DELETED_KEY:
            return queryset.filter(deleted_at__isnull=False)  # WHERE deleted_at IS NOT NULL
        if self.value() == self.NONDELETED_KEY:
            return queryset.filter(deleted_at__isnull=True)   # WHERE deleted_at IS NULL
        return queryset.all()                                 # "All": no filter
```

How it works:

```
 click "Deleted"
       │
       ▼
 /custom_admin/auths/customuser/?is_deleted=deleted
                                 └───┬────┘ └──┬──┘
                                     │         └── value from lookups()
                                     └── parameter_name
       │
       ▼
 self.value() == "deleted"  ──►  queryset()  ──►  .filter(deleted_at__isnull=False)
```

| Part             | Job                                                                 |
|------------------|---------------------------------------------------------------------|
| `title`          | heading of the filter block (`By is deleted object`)                |
| `parameter_name` | key in the URL: `?is_deleted=...`                                   |
| `lookups()`      | the options: the first value goes to the URL, the second is for people |
| `self.value()`   | which option is chosen now (`None` = "All")                         |
| `queryset()`     | returns the filtered rows                                           |

To use it, put the **class** (not a string) into `list_filter`:

```python
list_filter = (
    "is_staff",
    "is_active",
    IsDeletedListFilter,
)
```

> A filter only changes the URL. You can bookmark `?is_deleted=deleted` or send it to a colleague, and they will see the same list.

---

## 7. The edit page

Clicking an object opens its form, the **change form**. Here we decide which fields to show, in what order, and which ones can't be edited.

```
 Change user                       [Save]  ◄── save_on_top: buttons at the top too
┌─ General information ──────────────────────────┐
│  ID:              1                            │ ◄── readonly_fields
│  Email:           ali@mail.com                 │ ◄── read-only after creation
│  Full name:       [ Ali Aliyev         ]       │
├─ Permissions ──────────────────────────────────┤
│  [x] Is staff        [x] Is active             │ ◄── ("is_staff", "is_active")
│  User permissions:  [ available ] ► [ chosen ] │ ◄── filter_horizontal
├─ Date and time information ────────────────────┤
│  Created at:      Oct. 2, 2026, 8:19 a.m.      │ ◄── readonly_fields
│  Updated at:      Oct. 2, 2026, 8:19 a.m.      │
│  Deleted at:      -                            │
└────────────────────────────────────────────────┘
                                         [Save]
```

### `fields` vs `fieldsets`

`fields` is just a list of fields in order. A **tuple inside** puts fields on one line:

```python
fields = (
    "id",
    "email",
    ("full_name", "password"),   # two fields in one row
)
```

`fieldsets` does the same, but splits the form into **named blocks**:

```python
fieldsets = (
    (
        'General information',               # block title
        {
            'fields': (
                "id",
                "email",
                "full_name",
            )
        },
    ),
    (
        'Permissions',
        {
            'fields': (
                ("is_staff", "is_active"),   # one row
                "user_permissions",
            )
        },
    ),
    (
        'Date and time information',
        {
            'fields': (
                "created_at",
                "updated_at",
                "deleted_at",
            )
        },
    ),
)
```

> ⚠️ Use **either** `fields` **or** `fieldsets`, not both. Django will show an error.

> A block can be closed by default: add `'classes': ('collapse',)` next to `'fields'`. Useful for blocks you rarely open, like the dates.

### Read-only fields

```python
readonly_fields = (
    "id",
    "created_at",
    "updated_at",
    "deleted_at",
)
```

Why we need them:

- `created_at` (`auto_now_add`) and `updated_at` (`auto_now`) are filled in by Django and **can't be edited**. If you put them in `fields` / `fieldsets` without `readonly_fields`, you get an error:
  `'created_at' cannot be specified for CustomUser model form as it is a non-editable field`.
- `id` is not shown in a form at all unless it's in `readonly_fields`.
- `deleted_at` can be edited, but we don't want anyone to "delete" a user by typing a date by hand.

### Many-to-many: `filter_horizontal`

`user_permissions` is a `ManyToManyField` with dozens of permissions. By default it's a small box where you select items with Ctrl+click. `filter_horizontal` turns it into two lists with search and arrows:

```
 Available user permissions               Chosen user permissions
┌──────────────────────────────┐         ┌──────────────────────────────┐
│ Filter: [ task         ]     │         │ CRM | task | Can view task   │
│ CRM | task | Can add task    │   ──►   │ CRM | task | Can change task │
│ CRM | task | Can delete task │   ◄──   │                              │
└──────────────────────────────┘         └──────────────────────────────┘
```

`filter_vertical` is the same, but the two lists are one above the other.

### Small extras

| Attribute            | What it does                                      |
|----------------------|---------------------------------------------------|
| `save_on_top = True` | Save / Delete buttons also at the top of the form |

### Settings that change: `get_...()` methods

Attributes like `readonly_fields` are the same for every user and every object. But sometimes we need a different result in different cases. Example: an email is entered when **creating** a user, but must not change after that.

Most attributes have a method with the same name and the `get_` prefix. The method gets `request` (who opened the page) and `obj` (which object is open) and returns the value:

```python
def get_readonly_fields(self, request: WSGIRequest, obj: CustomUser | None = None) -> tuple[str, ...]:
    if obj:                       # the change page: the user already exists
        return (
            "email",
            "password",
        ) + self.readonly_fields
    return self.readonly_fields   # the add page: obj is None
```

| Page                     | `obj`    | Read-only                       |
|--------------------------|----------|---------------------------------|
| Add (`.../add/`)         | `None`   | `id`, dates                     |
| Change (`.../1/change/`) | the user | `id`, dates + `email`, `password` |

| Attribute         | Method                                |
|-------------------|---------------------------------------|
| `fields`          | `get_fields(request, obj)`            |
| `fieldsets`       | `get_fieldsets(request, obj)`         |
| `readonly_fields` | `get_readonly_fields(request, obj)`   |
| `list_display`    | `get_list_display(request)`           |
| `list_filter`     | `get_list_filter(request)`            |
| `search_fields`   | `get_search_fields(request)`          |

With `request.user` you can show different things to different people:

```python
def get_fields(self, request: WSGIRequest, obj: CustomUser | None = None) -> tuple[str, ...]:
    if request.user.is_superuser:
        return ("id", "email", "full_name", "is_superuser")
    return ("id", "email", "full_name")
```

> In our code `get_fields` is commented out: we use `fieldsets`, and when `fieldsets` is set, `get_fields` is not used for the form.

---

## 8. Your own form: `ModelForm`

The add and edit pages in the admin are **forms**. The admin builds a form for every model by itself. This form is a `ModelForm`: its fields and basic checks come from the model (required fields, `max_length`, `unique`, constraints).

Sometimes this is not enough. Then we write our own form class and give it to the admin. We need our own form when we want:

- an **extra check** that the model doesn't have;
- a **different input** (widget): a placeholder, a big text area, radio buttons;
- **different labels or hints**, only in the admin.

Our project has no forms yet. Let's add one for `Role`.

### Step 1. The form

Forms live in the app's `forms.py`. Create `apps/crm/forms.py`:

```python
from typing import Any

from django.core.exceptions import ValidationError
from django.forms import ModelForm, TextInput

from apps.crm.models import Role


class RoleAdminForm(ModelForm):
    """Role form for the admin panel."""

    class Meta:
        model = Role             # the model of the form
        fields = "__all__"       # which fields: "__all__" = all of them
        widgets = {
            "name": TextInput(attrs={"placeholder": "e.g. Developer"}),
        }
        labels = {
            "update_permission": "Is able to update data",
        }

    def clean_name(self) -> str:
        """Check one field: the role name."""
        name: str = self.cleaned_data["name"]
        if name.lower() == "admin":
            raise ValidationError("This name is not allowed. Choose another one.")
        return name

    def clean(self) -> dict[str, Any]:
        """Check several fields together."""
        cleaned_data: dict[str, Any] = super().clean()
        can_read: bool = cleaned_data.get("readonly_permission", False)
        can_change: bool = (
            cleaned_data.get("create_permission")
            or cleaned_data.get("update_permission")
            or cleaned_data.get("delete_permission")
        )
        if can_change and not can_read:
            raise ValidationError("A role that changes data must also be able to read it.")
        return cleaned_data
```

### Step 2. Give the form to the admin

```python
# apps/crm/admin.py
from apps.crm.forms import RoleAdminForm


@register(Role)
class RoleAdmin(ModelAdmin):
    """
    Role admin class configuration.
    """

    form = RoleAdminForm
```

That's all. Now the add and edit pages of roles use our form.

### What goes into `Meta`

| Option           | What it does                                     |
|------------------|--------------------------------------------------|
| `model`          | the model of the form                            |
| `fields`         | which fields to use; `"__all__"` = all of them   |
| `exclude`        | which fields not to use (instead of `fields`)    |
| `widgets`        | how an input looks                               |
| `labels`         | field names, only in this form                   |
| `help_texts`     | grey hints, only in this form                    |
| `error_messages` | your own text for standard errors                |

> `labels` and `help_texts` in a form change the text **without a migration**. `verbose_name` and `help_text` in the model (§4) change the text everywhere, but create a migration.

> ⚠️ `Meta.fields` or `Meta.exclude` is required. Without them Django won't start: `Creating a ModelForm without either the 'fields' attribute or the 'exclude' attribute is prohibited`.

> If the admin has `fields` or `fieldsets`, **they** decide which fields are shown. So `fields = "__all__"` in the form is OK.

### Widgets

A **widget** is how an input looks on the page. Every field type has a default widget, and we can change it:

| Widget          | Looks like             | Default for                        |
|-----------------|------------------------|------------------------------------|
| `TextInput`     | one-line input         | `CharField`                        |
| `Textarea`      | big multi-line input   | `TextField`                        |
| `NumberInput`   | input for numbers      | `IntegerField`, `DecimalField`     |
| `CheckboxInput` | checkbox               | `BooleanField`                     |
| `Select`        | dropdown               | `ForeignKey`, fields with `choices` |
| `RadioSelect`   | radio buttons          | —                                  |

`attrs={...}` adds HTML attributes to the input: `placeholder`, `rows` for a `Textarea`, and so on. For example, a smaller text area for `Task.description`:

```python
widgets = {
    "description": Textarea(attrs={"rows": 3}),
}
```

### How the checks work

When you click "Save", Django checks the form in this order:

```
 click "Save"
      │
      ▼
 1. every field: is it filled in? max_length? the right type?
      │
      ▼
 2. clean_<field>()   ◄── our check for ONE field
      │
      ▼
 3. clean()           ◄── our check for SEVERAL fields together
      │
      ▼
 4. the model: its clean() (Lecture 4, §8), unique, constraints
      │
      ├── no errors  ──►  the object is saved
      └── errors     ──►  the form opens again with red messages
```

| Method            | Checks                  | The error is shown     |
|-------------------|-------------------------|------------------------|
| `clean_<field>()` | one field               | above this field       |
| `clean()`         | several fields together | at the top of the form |

What the admin shows if both checks fail:

```
 Add role

 Please correct the errors below.
 • A role that changes data must also be able to read it.   ◄── from clean()

 • This name is not allowed. Choose another one.            ◄── from clean_name()
 Role's name:              [ admin                ]
 Is able to read data:     [ ]
 Is able to create data:   [x]
```

> Inside `clean()` you can also show an error above a field: `self.add_error("readonly_permission", "Turn this on.")`.

**Good to know:**

- `clean_<field>()` must **return** the value. Without `return`, the field becomes `None`.
- Take values from `self.cleaned_data`: there they are already checked and converted (a checked checkbox → `True`).
- `clean()` runs even if a field already has an error. That field is then **not** in `cleaned_data`, so use `.get("field")`, not `["field"]`.
- A form `CharField` removes spaces at the start and the end by itself: `" Admin "` comes as `"Admin"`.
- For form errors raise `ValidationError`: Django shows its text to the user. Any other exception (`ValueError`, `KeyError`) is a server error `500`.

---

## 9. Permissions

### Django's built-in permissions

For **every** model Django creates 4 permissions by itself (during `migrate`):

| Permission       | Code              | Allows                           |
|------------------|-------------------|----------------------------------|
| Can add task     | `crm.add_task`    | open the add form and create     |
| Can change task  | `crm.change_task` | edit                             |
| Can delete task  | `crm.delete_task` | delete                           |
| Can view task    | `crm.view_task`   | see the list and open objects    |

A user gets them through `user_permissions` (one by one) or through **groups** (`groups`, e.g. "Managers", "Support"). A superuser has all of them automatically.

```python
>>> user.has_perm("crm.view_task")
True
```

The admin checks them by itself. A staff user with no permissions logs in and sees "You don't have permission to view or edit anything."

### Our own rules: `has_..._permission()` methods

Sometimes the rule is not about **who** but about **which object**: "you can't delete yourself". For this `ModelAdmin` has 5 methods. Each returns `True` (allowed) or `False` (forbidden):

| Method                                | Controls                       | If it returns `False`                    |
|---------------------------------------|--------------------------------|------------------------------------------|
| `has_module_permission(request)`      | the model on the admin main page | the model disappears from the menu     |
| `has_view_permission(request, obj)`   | viewing                        | the list and objects can't be opened     |
| `has_add_permission(request)`         | adding                         | the "Add" button disappears              |
| `has_change_permission(request, obj)` | editing                        | the form opens **read-only**             |
| `has_delete_permission(request, obj)` | deleting                       | the "Delete" button disappears           |

What `obj` is:

- `obj=None`: the question is about the model in general (the list page, the menu);
- `obj=<user>`: the question is about one object (its page).

> ⚠️ `has_module_permission` only **hides** the model from the menu. A direct link still opens it. To really block access, use `has_view_permission`.

Our code:

```python
def has_change_permission(self, request: WSGIRequest, obj: CustomUser | None = None) -> bool:
    """Nobody can edit users: the form is read-only."""
    return False

def has_delete_permission(self, request: WSGIRequest, obj: CustomUser | None = None) -> bool:
    cur_user: CustomUser | None = getattr(request, "user", None)
    if obj and cur_user and cur_user == obj:   # 1. you can't delete yourself
        return False

    if obj and obj.deleted_at is None:         # 2. only users that aren't deleted yet
        return True
    return False                               # 3. obj=None: no "Delete selected" in the list
```

Rule by rule:

1. You opened your own page: there is no "Delete" button. So an admin can't delete their own account by mistake.
2. A user who is already soft-deleted can't be "deleted" again.
3. On the list page `obj` is `None` → `False` → the action "Delete selected users" (delete many rows at once) disappears. Why this matters, see below.

> ⚠️ **Soft delete in the admin.**
> The **Delete** button on an object's page calls `obj.delete()`, which is our soft delete from `AbstractBaseModel` ✅.
> The **"Delete selected"** action on the list page calls `queryset.delete()`, which is a **real** `DELETE` from the database ❌ (Lecture 4, §5).
> That's why we hide this action.

> **Good to know:** before deleting, the admin looks at related objects. If the user has tasks or projects with `on_delete=PROTECT`, the admin will not delete the user and shows the message "...would require deleting the following protected related objects". This happens even though our `delete()` only sets `deleted_at`.

### Why does `cur_user == obj` work?

`request.user` and `obj` are two **different Python objects**, loaded from the database separately. But Django models have their own `__eq__` method (this is what `==` calls): two objects are equal if they are the **same model** with the **same `pk`**.

The small class `A` at the bottom of `apps/auths/admin.py` shows the idea:

```python
class A:

    def __init__(self, value: str):
        self.id = value

    def __eq__(self, obj: "A") -> bool:
        if self.id == obj.id:
            return True
        return False


a = A("A")
b = A("A")


print(a == b)   # True: different objects, but the same id
```

Without `__eq__`, `a == b` is `False`, because by default Python checks if it is one and the same object (`a is b`).

### Careful with `return True`

In our code `has_module_permission`, `has_add_permission` and `has_view_permission` always return `True`. This means Django's permissions are not checked: **every** staff user sees and adds users, even without `auths.view_customuser`. That's OK for a demo. In real projects, check your rule first, and then call `super()` so Django still checks the permissions:

```python
def has_delete_permission(self, request: WSGIRequest, obj: CustomUser | None = None) -> bool:
    if obj and obj == request.user:
        return False                                      # our rule
    return super().has_delete_permission(request, obj)    # + Django's permissions
```

---

## 10. Custom user in the admin: the password trap

`CustomUserAdmin` is a regular `ModelAdmin`. For users this is a problem: the password must be stored as a **hash** (Lecture 4, §9), but a regular form does not hash anything.

| What we do                                       | What happens                                                                   |
|--------------------------------------------------|--------------------------------------------------------------------------------|
| Leave `password` out of the form (our case)      | a new user gets an **empty** password → can't log in                           |
| Put `password` in the form                       | the password is saved **as plain text** → `check_password()` fails → can't log in, and the password is readable in the database |

So for now we create users **only through the manager**, which calls `set_password()`:

```bash
python manage.py createsuperuser
```

```python
>>> from apps.auths.models import CustomUser
>>> CustomUser.objects.create_user(email="dana@mail.com", full_name="Dana Seri", password="secret123")
```

And we use the admin to view, filter and manage users.

> **The right way:** Django has a ready-made admin class for users: `django.contrib.auth.admin.UserAdmin`. It asks for the password twice, hashes it, and has a "Change password" link. But it is made for the default `User` with `username`, and our user has no `username`. You will find out how to use it with our user in Practice Work #2.

---

## 11. Bonus: more simple settings

These settings are not in our project code. Each one takes one or two lines. Try them yourself: find the name in the [docs](https://docs.djangoproject.com/en/5.0/ref/contrib/admin/) and add it to one of our admin classes.

| Setting                                               | Page        | What it does                                        | Try it on                                    |
|-------------------------------------------------------|-------------|-----------------------------------------------------|----------------------------------------------|
| `admin.site.site_header`, `site_title`, `index_title` | whole admin | your own titles instead of "Django administration"  | `settings/urls.py`                           |
| `ordering`                                            | list        | default order of rows                               | users: newest first                          |
| `date_hierarchy`                                      | list        | links above the list: year → month → day            | users, by `created_at`                       |
| `search_help_text`                                    | list        | grey hint under the search box                      | users: "Search by ID or email"               |
| `empty_value_display`                                 | list        | text for empty values instead of `-`                | any model with `deleted_at`                  |
| `show_facets`                                         | list        | numbers next to the filter options: `Yes (12)`      | users                                        |
| `@display(boolean=True)`                              | list        | a method column with ✔ / ✖ icons, no HTML needed    | the "Status" column without `mark_safe()`    |
| `exclude`                                             | form        | hides fields: the opposite of `fields`              | roles: hide `deleted_at`                     |
| `save_as`                                             | form        | a "Save as new" button: saves a copy of the object  | roles: they are similar to each other        |
| `radio_fields`                                        | form        | radio buttons instead of a dropdown                 | tasks: `project`                             |
| `raw_id_fields`                                       | form        | an input for the id instead of a huge dropdown      | tasks: `author`                              |
| `inlines` + `TabularInline`                           | form        | edit related rows right on the object's page        | projects: members with roles (`UserProject`) |

**Good to know:**

- `show_facets` counts rows with extra database queries. On a very big table the page can become slow.
- `members` can't be put into `fields`: it uses its own table (`through="UserProject"`), and Django shows the error `admin.E013`. An inline is the right way here.
- The "Delete?" checkbox in an inline calls `obj.delete()`, so it is our soft delete: the row stays.
- `Role` has no `__str__` yet, so dropdowns and inlines show `Role object (1)`. Add `__str__` first (§4).

---

## 12. Check it

```bash
python manage.py makemigrations
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open http://127.0.0.1:8000/custom_admin/ and log in with your email and password. Then try:

1. **Users:** search by a part of an email; choose the filter "By is deleted object → Deleted" and look at the URL.
2. **Your own user:** the form is read-only and there is no "Delete" button.
3. **Another user** (create one in the shell): Delete → the row stays in the list, `deleted_at` is set, the "Status" column turns red.
4. **CRM:** the heading says "CRM", the menu says "Statuses" (not "Statuss"), projects show their names.
5. **Roles** (after §8): add a role named `admin` with only "Is able to create data" turned on. You should see both errors: from `clean_name()` and from `clean()`.

---

## 13. Cheat sheet

| Attribute / method          | Page        | What it does                                   |
|-----------------------------|-------------|------------------------------------------------|
| `list_display`              | list        | table columns (fields or methods)              |
| `list_display_links`        | list        | which columns are links                        |
| `list_filter`               | list        | filters on the right (fields or filter classes) |
| `search_fields`             | list        | search box                                     |
| `list_per_page`             | list        | rows per page                                  |
| `list_editable`             | list        | edit right in the table                        |
| `fields`                    | form        | which fields, in what order                    |
| `fieldsets`                 | form        | fields split into named blocks                 |
| `readonly_fields`           | form        | fields that can't be edited                    |
| `filter_horizontal`         | form        | a convenient widget for many-to-many           |
| `save_on_top`               | form        | buttons at the top too                         |
| `form`                      | form        | our own `ModelForm`: checks, widgets, labels   |
| `get_<attribute>()`         | both        | the same setting, but depends on `request` / `obj` |
| `has_<action>_permission()` | both        | allow or forbid view / add / change / delete   |

---

## 14. Common mistakes

| Mistake                                              | How to do it right                                         |
|------------------------------------------------------|------------------------------------------------------------|
| `CRM_ADMIN_URL=custom_admin` without `/`             | `CRM_ADMIN_URL=custom_admin/`                              |
| Can't log in to the admin                            | check `is_staff=True` and `is_active=True`                 |
| An object shows as `Project object (1)`              | add `__str__`                                              |
| `Statuss` in the menu                                | set `Meta.verbose_name_plural`                             |
| Both `fields` and `fieldsets`                        | choose one                                                 |
| `created_at` in `fields` → error                     | add it to `readonly_fields`                                |
| A column in both `list_editable` and `list_display_links` | a column is either a link or an input                 |
| `members` (M2M with `through=`) in `fields` → `admin.E013` | use an inline (§11)                                  |
| `ModelForm` without `Meta.fields`                    | add `fields` (or `exclude`)                                |
| `clean_<field>()` without `return`                   | always `return` the value                                  |
| `cleaned_data["field"]` in `clean()` → `KeyError`    | `cleaned_data.get("field")`                                |
| `ValueError` in a form check → error `500`           | `raise ValidationError(...)`                               |
| `mark_safe()` with user data                         | `format_html()`                                            |
| `has_..._permission()` always returns `True`         | your rule + `super()`                                      |
| "Delete selected" with soft delete                   | it does a real `DELETE`, turn it off                       |
| Creating users through a regular `ModelAdmin`        | `createsuperuser` / `create_user()`, or `UserAdmin`        |

---

## Source code

The code for week 5 is in the `week-5-custom-user-admin` branch: https://github.com/MaratulyTemirbolat/crm-django/tree/week-5-custom-user-admin

📖 Docs: [The Django admin site](https://docs.djangoproject.com/en/5.0/ref/contrib/admin/)
