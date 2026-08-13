import difflib
import re

from core.router import Command


class CommandParser:
    """
    Преобразует естественную текстовую команду
    в нормализованный объект Command.

    Примеры:

        открой хром
        закрой фотошоп
        найди рецепт борща
        найди видео синтвейв
        отправь сообщение вася привет

    Составные команды разбираются отдельно
    в CommandProcessor.
    """

    OPEN_WORDS = {
        "открой",
        "запусти",
        "запустить",
        "открыть",
    }

    CLOSE_WORDS = {
        "закрой",
        "закрыть",
        "выключи",
    }

    SEARCH_WORDS = {
        "найди",
        "найти",
        "поищи",
    }

    SEND_WORDS = {
        "напиши",
        "отправь",
    }

    MATCH_CUTOFF = 0.7

    # Слова, которые могут соединять несколько команд.
    CONJUNCTIONS = {
        "и",
    }

    def parse(self, text: str) -> Command | None:
        """
        Преобразует одну команду в Command.

        Важно:
        parse() работает только с одной логической
        командой.

        Составные команды обрабатывает CommandProcessor.
        """

        text = text.lower().strip()

        if not text:
            return None

        words = re.split(r"\s+", text)

        if not words:
            return None

        action = words[0]

        rest_words = words[1:]

        # Поддержка:
        #
        # "отправь сообщение васе привет"
        # "отправь смс васе привет"
        #
        if rest_words and rest_words[0] in {
            "сообщение",
            "смс",
        }:
            rest_words = rest_words[1:]

        rest = " ".join(rest_words).strip()

        matched = self._match_action(action)

        if matched is None:
            return None

        category, _ = matched

        # ------------------------------------------
        # ОТКРЫТЬ ПРОГРАММУ
        # ------------------------------------------

        if category == "open":
            if not rest:
                return None

            return Command(
                skill_id="system.open_program",
                arguments={
                    "name": rest,
                },
            )

        # ------------------------------------------
        # ЗАКРЫТЬ ПРОГРАММУ
        # ------------------------------------------

        if category == "close":
            if not rest:
                return None

            return Command(
                skill_id="system.close_program",
                arguments={
                    "name": rest,
                },
            )

        # ------------------------------------------
        # ПОИСК
        # ------------------------------------------

        if category == "search":
            if not rest_words:
                return None

            # "найди видео синтвейв"
            #
            # → youtube.search
            if rest_words[0] == "видео":
                query = " ".join(
                    rest_words[1:]
                ).strip()

                if not query:
                    return None

                return Command(
                    skill_id="youtube.search",
                    arguments={
                        "query": query,
                    },
                )

            # "найди рецепт борща"
            #
            # → browser.search
            query = " ".join(
                rest_words
            ).strip()

            if not query:
                return None

            return Command(
                skill_id="browser.search",
                arguments={
                    "query": query,
                },
            )

        # ------------------------------------------
        # TELEGRAM
        # ------------------------------------------

        if category == "send":
            if len(rest_words) < 2:
                return None

            recipient = rest_words[0]

            message_text = " ".join(
                rest_words[1:]
            ).strip()

            if not message_text:
                return None

            return Command(
                skill_id="telegram.send_message",
                arguments={
                    "recipient": recipient,
                    "text": message_text,
                },
            )

        return None

    def _match_action(
        self,
        action: str,
    ) -> tuple[str, str] | None:
        """
        Определяет категорию действия.

        Поддерживает небольшие ошибки распознавания Vosk.

        Например:

            открой
            отрой
            открoй

        могут быть сопоставлены через difflib.
        """

        all_words = {
            word: "open"
            for word in self.OPEN_WORDS
        }

        all_words.update({
            word: "close"
            for word in self.CLOSE_WORDS
        })

        all_words.update({
            word: "search"
            for word in self.SEARCH_WORDS
        })

        all_words.update({
            word: "send"
            for word in self.SEND_WORDS
        })

        if action in all_words:
            return (
                all_words[action],
                action,
            )

        close = difflib.get_close_matches(
            action,
            all_words.keys(),
            n=1,
            cutoff=self.MATCH_CUTOFF,
        )

        if close:
            matched_word = close[0]

            return (
                all_words[matched_word],
                matched_word,
            )

        return None

    def split_compound(
        self,
        text: str,
    ) -> list[str]:
        """
        Разбивает фразу на потенциальные команды.

        Например:

            "открой хром и фотошоп"

        превращается в:

            [
                "открой хром",
                "фотошоп",
            ]

        А:

            "открой ютуб и найди рецепт борща"

        превращается в:

            [
                "открой ютуб",
                "найди рецепт борща",
            ]

        Важно:
        здесь пока только синтаксическое разделение.
        Нормализация второй части выполняется
        CommandProcessor.
        """

        text = text.lower().strip()

        if not text:
            return []

        parts = re.split(
            r"\s+\bи\b\s+",
            text,
        )

        return [
            part.strip()
            for part in parts
            if part.strip()
        ]