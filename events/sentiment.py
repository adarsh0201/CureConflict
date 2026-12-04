from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer


analyzer = SentimentIntensityAnalyzer()


def get_sentiment_score(text):
    """
    Return the VADER compound sentiment score.

    Range:
        -1.0 = strongly negative
         0.0 = neutral
        +1.0 = strongly positive
    """

    if not text:
        return 0.0

    scores = analyzer.polarity_scores(text)

    return scores["compound"]