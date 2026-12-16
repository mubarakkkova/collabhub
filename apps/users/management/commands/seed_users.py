"""Fill the DB with test users: python manage.py seed_users 10."""

import random
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from apps.users.models import (
    BloggerProfile,
    BusinessProfile,
    CustomUser,
    Language,
    Niche,
    SocialAccount,
    SocialPlatform,
    UserRole,
)


class Command(BaseCommand):
    """Creates businesses, bloggers, their profiles, niches and social accounts."""

    help = "Create test businesses and bloggers with profiles, niches and accounts."

    DEFAULT_PASSWORD = "Collab12345"
    EMAIL_DOMAIN = "collabhub.kz"
    # slug, name, name_ru, name_kk, description, description_ru, description_kk
    NICHES: tuple[tuple[str, str, str, str, str, str, str], ...] = (
        (
            "beauty",
            "Beauty",
            "Красота",
            "Сұлулық",
            "Cosmetics, skin care and makeup.",
            "Косметика, уход за кожей и макияж.",
            "Косметика, тері күтімі және макияж.",
        ),
        (
            "food",
            "Food",
            "Еда",
            "Тамақ",
            "Restaurants, cafes, recipes and food delivery.",
            "Рестораны, кафе, рецепты и доставка еды.",
            "Мейрамханалар, кафелер, рецепттер және тамақ жеткізу.",
        ),
        (
            "tech",
            "Tech",
            "Технологии",
            "Технологиялар",
            "Gadgets, apps and electronics reviews.",
            "Гаджеты, приложения и обзоры электроники.",
            "Гаджеттер, қосымшалар және электроника шолулары.",
        ),
        (
            "travel",
            "Travel",
            "Путешествия",
            "Саяхат",
            "Trips, hotels and tours.",
            "Поездки, отели и туры.",
            "Сапарлар, қонақүйлер және турлар.",
        ),
        (
            "sport",
            "Sport",
            "Спорт",
            "Спорт",
            "Fitness, sports nutrition and healthy lifestyle.",
            "Фитнес, спортивное питание и здоровый образ жизни.",
            "Фитнес, спорттық тамақтану және салауатты өмір салты.",
        ),
        (
            "fashion",
            "Fashion",
            "Мода",
            "Сән",
            "Clothes, shoes and accessories.",
            "Одежда, обувь и аксессуары.",
            "Киім, аяқ киім және аксессуарлар.",
        ),
        (
            "education",
            "Education",
            "Образование",
            "Білім",
            "Courses, languages and self-development.",
            "Курсы, языки и саморазвитие.",
            "Курстар, тілдер және өзін-өзі дамыту.",
        ),
        (
            "gaming",
            "Gaming",
            "Игры",
            "Ойындар",
            "Video games, streams and esports.",
            "Видеоигры, стримы и киберспорт.",
            "Бейне ойындар, стримдер және киберспорт.",
        ),
    )
    FIRST_NAMES = (
        "Aruzhan",
        "Dias",
        "Aigerim",
        "Nurlan",
        "Madina",
        "Yerlan",
        "Dana",
        "Alikhan",
    )
    LAST_NAMES = ("Akhmetov", "Bekova", "Serikov", "Omarova", "Kassymov", "Zhunusova")
    CITIES = ("Almaty", "Astana", "Shymkent", "Karaganda", "Aktobe")
    BRANDS = ("Aru", "Nomad", "Altyn", "Tumar", "Qyran", "Dala")
    INDUSTRIES = ("Coffee", "Cosmetics", "Fitness", "Tech", "Travel", "Fashion")
    BIOS = (
        "Honest reviews and daily life.",
        "I test products so you don't have to.",
        "Short videos about things I love.",
        "Lifestyle blog from Kazakhstan.",
        "",
    )
    PROFILE_URLS: dict[str, str] = {
        SocialPlatform.INSTAGRAM: "https://instagram.com/{}",
        SocialPlatform.TIKTOK: "https://tiktok.com/@{}",
        SocialPlatform.YOUTUBE: "https://youtube.com/@{}",
        SocialPlatform.TELEGRAM: "https://t.me/{}",
    }
    MIN_PRICE = 20_000
    MAX_PRICE = 500_000
    MIN_FOLLOWERS = 1_000
    MAX_FOLLOWERS = 500_000
    MAX_NICHES_PER_BLOGGER = 3

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "count",
            type=int,
            help="How many businesses and how many bloggers to create.",
        )

    def __create_niches(self) -> int:
        """Create the niches that are not in the DB yet. Return how many."""
        taken_slugs: set[str] = set(
            Niche.objects.alive().values_list("slug", flat=True)
        )
        taken_names: set[str] = set(
            Niche.objects.alive().values_list("name", flat=True)
        )
        niches_to_create: list[Niche] = [
            Niche(
                slug=slug,
                name=name,
                name_ru=name_ru,
                name_kk=name_kk,
                description=description,
                description_ru=description_ru,
                description_kk=description_kk,
            )
            for (
                slug,
                name,
                name_ru,
                name_kk,
                description,
                description_ru,
                description_kk,
            ) in self.NICHES
            if slug not in taken_slugs and name not in taken_names
        ]
        Niche.objects.bulk_create(niches_to_create)
        return len(niches_to_create)

    def __create_users(self, role: UserRole, count: int) -> list[CustomUser]:
        """Create users with emails like business1@collabhub.kz, blogger1@..."""
        prefix: str = role.value
        taken_emails: set[str] = set(
            CustomUser.objects.filter(email__startswith=prefix).values_list(
                "email", flat=True
            )
        )
        # One hash for everyone: make_password is slow on purpose.
        password_hash: str = make_password(self.DEFAULT_PASSWORD)

        users: list[CustomUser] = []
        number: int = 0
        while len(users) < count:
            number += 1
            email: str = f"{prefix}{number}@{self.EMAIL_DOMAIN}"
            if email in taken_emails:
                continue
            users.append(
                CustomUser(
                    email=email,
                    full_name=(
                        f"{random.choice(self.FIRST_NAMES)} "
                        f"{random.choice(self.LAST_NAMES)}"
                    ),
                    role=role,
                    password=password_hash,
                    is_active=True,
                    is_email_verified=True,
                    preferred_language=random.choice(Language.values),
                )
            )
        CustomUser.objects.bulk_create(users)
        return users

    def __create_business_profiles(
        self, users: list[CustomUser]
    ) -> list[BusinessProfile]:
        """One business profile for every business user."""
        profiles: list[BusinessProfile] = []
        user: CustomUser
        for user in users:
            company_name: str = (
                f"{random.choice(self.BRANDS)} {random.choice(self.INDUSTRIES)}"
            )
            city: str = random.choice(self.CITIES)
            profiles.append(
                BusinessProfile(
                    user=user,
                    company_name=company_name,
                    description=f"{company_name} is looking for bloggers in {city}.",
                    website=f"https://{company_name.lower().replace(' ', '-')}.kz",
                    city=city,
                )
            )
        BusinessProfile.objects.bulk_create(profiles)
        return profiles

    def __create_blogger_profiles(
        self, users: list[CustomUser]
    ) -> list[BloggerProfile]:
        """One blogger profile for every blogger user, nicknames like dana_15."""
        taken_nicknames: set[str] = set(
            BloggerProfile.objects.alive().values_list("nickname", flat=True)
        )
        profiles: list[BloggerProfile] = []
        user: CustomUser
        for user in users:
            nickname: str = f"{user.full_name.split()[0].lower()}_{user.pk}"
            while nickname in taken_nicknames:
                nickname = f"{nickname}_{random.randint(1, 99)}"
            taken_nicknames.add(nickname)
            profiles.append(
                BloggerProfile(
                    user=user,
                    nickname=nickname,
                    bio=random.choice(self.BIOS),
                    city=random.choice(self.CITIES),
                    price_per_post=Decimal(
                        random.randint(self.MIN_PRICE, self.MAX_PRICE) // 1000 * 1000
                    ),
                )
            )
        BloggerProfile.objects.bulk_create(profiles)
        return profiles

    def __add_niches(self, profiles: list[BloggerProfile], niches: list[Niche]) -> int:
        """Give every blogger 1-3 random niches (rows of the M2M table)."""
        through_model: Any = BloggerProfile.niches.through
        max_niches: int = min(self.MAX_NICHES_PER_BLOGGER, len(niches))
        links: list[Any] = [
            through_model(bloggerprofile_id=profile.pk, niche_id=niche.pk)
            for profile in profiles
            for niche in random.sample(niches, k=random.randint(1, max_niches))
        ]
        through_model.objects.bulk_create(links)
        return len(links)

    def __create_social_accounts(
        self, profiles: list[BloggerProfile]
    ) -> list[SocialAccount]:
        """Give every blogger 1-4 accounts on different platforms."""
        accounts: list[SocialAccount] = []
        profile: BloggerProfile
        for profile in profiles:
            platforms: list[str] = random.sample(
                SocialPlatform.values,
                k=random.randint(1, len(SocialPlatform.values)),
            )
            platform: str
            for platform in platforms:
                accounts.append(
                    SocialAccount(
                        blogger=profile,
                        platform=platform,
                        username=profile.nickname,
                        profile_url=self.PROFILE_URLS[platform].format(
                            profile.nickname
                        ),
                        followers_count=random.randint(
                            self.MIN_FOLLOWERS, self.MAX_FOLLOWERS
                        ),
                        is_verified=random.choice((True, False)),
                    )
                )
        SocialAccount.objects.bulk_create(accounts)
        return accounts

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        count: int = options["count"]
        if count <= 0:
            raise CommandError("count must be greater than 0.")

        start_time: datetime = datetime.now()

        niches_count: int = self.__create_niches()
        niches: list[Niche] = list(Niche.objects.alive())
        if not niches:
            raise CommandError("No niches. Check the NICHES list.")

        businesses: list[CustomUser] = self.__create_users(
            role=UserRole.BUSINESS, count=count
        )
        self.__create_business_profiles(users=businesses)

        bloggers: list[CustomUser] = self.__create_users(
            role=UserRole.BLOGGER, count=count
        )
        blogger_profiles: list[BloggerProfile] = self.__create_blogger_profiles(
            users=bloggers
        )
        links_count: int = self.__add_niches(profiles=blogger_profiles, niches=niches)
        accounts: list[SocialAccount] = self.__create_social_accounts(
            profiles=blogger_profiles
        )

        if options["verbosity"] >= 2:
            for user in businesses + bloggers:
                self.stdout.write(f"Created {user}")

        self.stdout.write(
            self.style.SUCCESS(
                f"Created {niches_count} niches, {len(businesses)} businesses, "
                f"{len(bloggers)} bloggers, {links_count} niche links "
                f"and {len(accounts)} social accounts"
            )
        )
        self.stdout.write(
            f"Test login: {businesses[0].email} / {bloggers[0].email}, "
            f"password: {self.DEFAULT_PASSWORD}"
        )
        self.stdout.write(
            f"Took {(datetime.now() - start_time).total_seconds():.2f} seconds"
        )
