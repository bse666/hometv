from pathlib import PurePath

from hometv.naming import parse_path


def test_series_episode_from_folders():
    info = parse_path(PurePath("Serien/Star Trek/Staffel 1/Star Trek - S01E02 - Der Käfig.mkv"))
    assert info.category == "Serien"
    assert info.series == "Star Trek"
    assert (info.season, info.episode) == (1, 2)
    assert info.title == "Der Käfig"
    assert info.tags == ["Serien", "Star Trek"]


def test_series_from_filename_only():
    info = parse_path(PurePath("Serien/Knight.Rider.s02e10.Some.Title.avi"))
    assert info.series == "Knight Rider"
    assert (info.season, info.episode) == (2, 10)
    assert info.title == "Some Title"


def test_alternative_episode_format():
    info = parse_path(PurePath("Cartoons/Show 3x07.mp4"))
    assert (info.season, info.episode) == (3, 7)


def test_movie_with_year():
    info = parse_path(PurePath("Filme/Science-Fiction/Alien (1979).mkv"))
    assert info.title == "Alien"
    assert info.year == 1979
    assert info.series is None
    assert info.tags == ["Filme", "Science-Fiction"]


def test_file_in_root():
    info = parse_path(PurePath("clip.mp4"))
    assert info.category is None
    assert info.title == "clip"
