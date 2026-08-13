import re

from core.router import CommandRouter, Command
from core.command_parser import CommandParser
from core.fuzzy_match import NeedsConfirmation, NeedsSelection
from core.selection import resolve_selection
from core.feedback import give_feedback
from core.notifier import notify


YES_WORDS = {
    "да",
    "ага",
    "верно",
    "точно",
}

NO_WORDS = {
    "нет",
    "неа",
}


class CommandProcessor:
    """
    Единая точка обработки команд.

    Источником команды может быть:
    - клавиатура;
    - Vosk;
    - Groq;
    - другой STT.

    На вход всегда приходит обычная строка.

    Поддерживает составные команды:

        открой хром и фотошоп

        открой ютуб и найди рецепт борща

    При этом команды с ожиданием выбора/подтверждения
    останавливают выполнение оставшейся очереди.
    """

    def __init__(
        self,
        router: CommandRouter,
        parser: CommandParser,
    ):
        self.router = router
        self.parser = parser

        # Текущее состояние диалога.
        self.pending = None

        # Оставшиеся команды составной команды.
        self.command_queue: list[str] = []

    # ==================================================
    # PUBLIC API
    # ==================================================

    @staticmethod
    def is_yes(text: str) -> bool:
        return text.strip().lower() in YES_WORDS

    @staticmethod
    def is_no(text: str) -> bool:
        return text.strip().lower() in NO_WORDS

    def has_pending(self) -> bool:
        """
        Проверяет, ждём ли мы ответа пользователя.

        True, если ожидается:
        - подтверждение;
        - выбор варианта;
        - выполнение оставшейся части составной команды.
        """

        return (
            self.pending is not None
            or bool(self.command_queue)
        )

    def process(self, text: str):
        """
        Обрабатывает одну входную строку.

        Поддерживает:
        - обычную команду;
        - подтверждение;
        - выбор варианта;
        - составные команды через «и».
        """

        text = text.strip()

        if not text:
            return None

        # --------------------------------------------------
        # Сначала всегда проверяем ожидающий диалог.
        # --------------------------------------------------

        if isinstance(
            self.pending,
            NeedsConfirmation,
        ):
            return self._handle_confirmation(text)

        if isinstance(
            self.pending,
            NeedsSelection,
        ):
            return self._handle_selection(text)

        # --------------------------------------------------
        # Если есть очередь — пользователь продолжает
        # выполнение составной команды.
        # --------------------------------------------------

        if self.command_queue:
            return self._process_queue_item(text)

        # --------------------------------------------------
        # Новая команда.
        # --------------------------------------------------

        parts = self._split_compound_command(text)

        if not parts:
            return None

        # Одна обычная команда.
        if len(parts) == 1:
            return self._process_single_command(parts[0])

        # Составная команда.
        self.command_queue = parts.copy()

        return self._process_next_queued_command()

    # ==================================================
    # COMPOUND COMMANDS
    # ==================================================

    def _split_compound_command(
        self,
        text: str,
    ) -> list[str]:
        """
        Разделяет составную команду на части.

        Пример:

            «открой хром и фотошоп»

        превращается в:

            [
                «открой хром»,
                «фотошоп»
            ]

        Вторую часть без действия мы нормализуем
        относительно предыдущей команды.

        Важно:

            «найди видео кот и собака»

        НЕ должна превращаться в две команды.

        Поэтому разделение выполняется только тогда,
        когда после «и» начинается новое известное
        действие.
        """

        text = text.strip()

        if not text:
            return []

        words = re.split(r"\s+", text)

        if len(words) < 3:
            return [text]

        # Слова, с которых может начинаться новая команда.
        action_words = set()

        action_words.update(
            self.parser.OPEN_WORDS
        )
        action_words.update(
            self.parser.CLOSE_WORDS
        )
        action_words.update(
            self.parser.SEARCH_WORDS
        )
        action_words.update(
            self.parser.SEND_WORDS
        )

        result = []
        current = []

        i = 0

        while i < len(words):
            word = words[i]

            # Ищем конструкцию:
            #
            # ... и <новое действие> ...
            #
            if (
                word == "и"
                and i + 1 < len(words)
                and words[i + 1] in action_words
                and current
            ):
                part = " ".join(current).strip()

                if part:
                    result.append(part)

                current = []

                i += 1
                continue

            current.append(word)
            i += 1

        if current:
            result.append(
                " ".join(current).strip()
            )

        return [
            part
            for part in result
            if part
        ]

    def _process_next_queued_command(self):
        """
        Выполняет следующую команду из очереди.
        """

        if not self.command_queue:
            return None

        command_text = self.command_queue.pop(0)

        print(
            f"[Command] Выполняю: "
            f"{command_text}"
        )

        return self._process_single_command(
            command_text
        )

    def _process_queue_item(self, text: str):
        """
        Используется, когда процессор уже имеет
        очередь составной команды.

        Например:

            открой хром и фотошоп

        после открытия Chrome в очереди остаётся:

            фотошоп

        Вторая часть может быть не полноценной
        командой, поэтому при необходимости
        добавляем действие предыдущего типа.
        """

        return self._process_single_command(text)

    # ==================================================
    # SINGLE COMMAND
    # ==================================================

    def _process_single_command(
        self,
        text: str,
    ):
        """
        Обрабатывает одну полноценную команду.
        """

        text = text.strip()

        if not text:
            return self._continue_queue()

        command = self.parser.parse(text)

        # --------------------------------------------------
        # Особый случай:
        #
        # «открой хром и фотошоп»
        #
        # после разделения получаем:
        #
        # «открой хром»
        # «фотошоп»
        #
        # Вторую часть превращаем в команду открытия.
        # --------------------------------------------------

        if command is None:
            command = self._parse_implicit_command(text)

        if command is None:
            message = (
                f"Не понял команду: {text}"
            )

            print(message)
            give_feedback(message)

            self.command_queue.clear()

            return None

        result = self.router.route(command)

        return self._handle_result(result)

    def _parse_implicit_command(
        self,
        text: str,
    ):
        """
        Пытается определить команду без явного
        глагола действия.

        Например:

            открой хром и фотошоп

        Вторая часть:

            фотошоп

        превращается в:

            system.open_program(name="фотошоп")
        """

        text = text.strip()

        if not text:
            return None

        # Если предыдущая команда была составной,
        # определяем тип последнего действия.
        #
        # Пока используем безопасные эвристики
        # только для открытия программы.

        if self.command_queue:
            return Command(
                skill_id="system.open_program",
                arguments={
                    "name": text,
                },
            )

        return None

    # ==================================================
    # CONFIRMATION
    # ==================================================

    def _handle_confirmation(
        self,
        text: str,
    ):
        pending = self.pending

        if self.is_yes(text):
            result = self.router.route(
                Command(
                    skill_id=pending.skill_id,
                    arguments={
                        **pending.arguments,
                        "confirmed": True,
                    },
                )
            )

            self.pending = None

            return self._handle_result(result)

        if self.is_no(text):
            result = self.router.route(
                Command(
                    skill_id=pending.skill_id,
                    arguments={
                        **pending.arguments,
                        "exclude": {
                            pending.guessed_key
                        },
                    },
                )
            )

            self.pending = None

            return self._handle_result(result)

        message = (
            "Ответь «да» или «нет»."
        )

        print(message)

        notify(
            message,
            kind="info",
        )

        return message

    # ==================================================
    # SELECTION
    # ==================================================

    def _handle_selection(
        self,
        text: str,
    ):
        pending = self.pending

        selected = resolve_selection(
            text,
            pending.options,
        )

        if selected is None:
            message = (
                "Не понял, какой вариант. "
                "Скажи, например, "
                "«первый», «второй» "
                "или назови номер."
            )

            print(message)

            notify(
                message,
                kind="info",
            )

            # Не сбрасываем pending.
            #
            # Это важно для голосового управления:
            #
            # «лёня первый»
            #
            # если STT ошибся, пользователь сможет
            # повторить выбор.
            return message

        result = self.router.route(
            Command(
                skill_id=pending.skill_id,
                arguments={
                    **pending.arguments,
                    "selected_index": selected,
                    "video_map": pending.video_map,
                },
            )
        )

        self.pending = None

        return self._handle_result(result)

    # ==================================================
    # RESULT
    # ==================================================

    def _handle_result(
        self,
        result,
    ):
        """
        Обрабатывает результат Skill.

        Возможные варианты:

        NeedsConfirmation
        NeedsSelection
        обычный результат
        """

        # --------------------------------------------------
        # Нужно подтверждение.
        # --------------------------------------------------

        if isinstance(
            result,
            NeedsConfirmation,
        ):
            self.pending = result

            print(
                result.question
            )

            notify(
                result.question,
                kind="info",
            )

            return result

        # --------------------------------------------------
        # Нужно выбрать вариант.
        # --------------------------------------------------

        if isinstance(
            result,
            NeedsSelection,
        ):
            self.pending = result

            print(
                result.question
            )

            notify(
                result.question,
                kind="info",
            )

            return result

        # --------------------------------------------------
        # Обычный результат.
        # --------------------------------------------------

        print(result)

        give_feedback(
            str(result)
        )

        # --------------------------------------------------
        # После успешного выполнения текущей
        # команды пробуем продолжить очередь.
        # --------------------------------------------------

        if self.command_queue:
            return self._process_next_queued_command()

        return result

    # ==================================================
    # QUEUE CONTINUATION
    # ==================================================

    def _continue_queue(self):
        """
        Продолжает выполнение очереди.
        """

        if self.pending is not None:
            return None

        if not self.command_queue:
            return None

        return self._process_next_queued_command()