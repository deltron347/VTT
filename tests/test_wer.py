import unittest

from vtt.sentences import SENTENCES, sentence
from vtt.wer import diff_words, normalize, wer


class NormalizeTests(unittest.TestCase):
    def test_lowercases_and_strips_punctuation(self):
        self.assertEqual(
            normalize("Hello, World!  It's  fine."),
            ["hello", "world", "it's", "fine"],
        )

    def test_curly_apostrophe_equals_straight(self):
        self.assertEqual(normalize("it’s"), normalize("it's"))
        self.assertEqual(wer("it's fine", "It’s fine."), 0.0)


class WerTests(unittest.TestCase):
    def test_identical_is_zero(self):
        self.assertEqual(wer("the cat sat", "the cat sat"), 0.0)

    def test_one_substitution_of_three(self):
        self.assertAlmostEqual(wer("the cat sat", "the bat sat"), 1 / 3)

    def test_one_deletion_of_four(self):
        self.assertEqual(wer("a b c d", "a c d"), 0.25)

    def test_insertion_against_two_words(self):
        self.assertEqual(wer("a b", "a b c"), 0.5)

    def test_empty_reference_and_hypothesis(self):
        self.assertEqual(wer("", ""), 0.0)

    def test_empty_reference_with_text(self):
        self.assertEqual(wer("", "x"), 1.0)

    def test_punctuation_and_case_ignored(self):
        self.assertEqual(wer("Hello world.", "hello, world"), 0.0)


class DiffWordsTests(unittest.TestCase):
    def test_substitution_tagged_replace(self):
        self.assertEqual(
            diff_words("the cat sat", "the bat sat"),
            [("the", "equal"), ("bat", "replace"), ("sat", "equal")],
        )

    def test_deleted_ref_word_included(self):
        self.assertEqual(
            diff_words("a b c", "a c"),
            [("a", "equal"), ("b", "delete"), ("c", "equal")],
        )

    def test_extra_hyp_words_in_replace_are_insert(self):
        self.assertEqual(
            diff_words("x", "y z"),
            [("y", "replace"), ("z", "insert")],
        )

    def test_extra_ref_words_in_replace_are_delete(self):
        self.assertEqual(
            diff_words("x y", "z"),
            [("z", "replace"), ("y", "delete")],
        )


class SentencesTests(unittest.TestCase):
    def test_ten_sentences(self):
        self.assertEqual(len(SENTENCES), 10)

    def test_sentence_wraps_modulo_ten(self):
        self.assertEqual(sentence(10), sentence(0))
        self.assertEqual(sentence(13), SENTENCES[3])


if __name__ == "__main__":
    unittest.main()
