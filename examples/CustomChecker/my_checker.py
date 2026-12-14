"""Check the example's single workspace-relative joke against the stage requirements."""

from pathlib import Path

from ucagent import Checker


class MyChecker(Checker):
    """Require Jimmy and the configured character count in a UTF-8 joke."""

    def __init__(self, joke_file, word_count_min, word_count_max, **kwargs):
        """Store the relative path and inclusive character limits supplied by the stage."""
        super().__init__()
        self.joke_file = joke_file
        self.word_count_min = word_count_min
        self.word_count_max = word_count_max
        self.set_human_check_needed(kwargs.get("need_human_check", False))

    def do_check(self, is_complete=False, **kwargs) -> tuple[bool, dict]:
        """Read the current joke, then check the character name and stripped text length."""
        try:
            joke = Path(self.get_path(self.joke_file)).read_text(encoding='utf-8').strip()
        except (OSError, UnicodeError) as error:
            return False, {"error_code": "JOKE_UNREADABLE", "artifact": self.joke_file,
                           "error": str(error), "next_action": "Write the UTF-8 joke file and call Check."}
        if "jimmy" not in joke.lower():
            return False, {"error_code": "JOKE_CHARACTER_MISSING", "artifact": self.joke_file,
                           "error": "The joke does not mention Jimmy.",
                           "next_action": "Include Jimmy in the joke and call Check."}
        if not self.word_count_min <= len(joke) <= self.word_count_max:
            return False, {"error_code": "JOKE_LENGTH", "artifact": self.joke_file,
                           "error": f"The joke contains {len(joke)} characters.",
                           "next_action": f"Edit it to {self.word_count_min}–{self.word_count_max} characters and call Check."}
        return True, {"joke": joke}
