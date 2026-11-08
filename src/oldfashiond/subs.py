import logging
import subprocess
from collections import OrderedDict
from enum import Enum
from os import close, unlink
from tempfile import mkstemp

from .encode import call_ffmpeg

logger = logging.getLogger(__name__)

SubFormat = Enum("SubFormat", "ASS SRT")


def determine_sub_format(fname):
    """
    Returns a SubFormat corresponding to the type of the subtitle file fname.
    Raises ValueError if it is not a supported format, or the required
    dependency is not present.
    """

    def is_srt(f):
        try:
            from srt import SRTParseError, parse

            # parse is lazy: exhaust it to actually parse the file
            list(parse(f, ignore_errors=False))
        except (ImportError, SRTParseError, UnicodeDecodeError):
            return False
        else:
            return True

    def is_ass(f):
        try:
            from ass import parse

            parse(f)
        except (ImportError, ValueError):
            return False
        else:
            return True

    fmt_tests = OrderedDict([(SubFormat.ASS, is_ass), (SubFormat.SRT, is_srt)])
    with open(fname, encoding="utf-8-sig") as f:
        for fmt, test in fmt_tests.items():
            if test(f):
                return fmt
            f.seek(0)

    raise ValueError(f"{fname} is not a supported subtitle file.")


def get_nth_sub_line(fname, n):
    """
    Returns a tuple (start, end) of the start and end times of the n:th line in
    the subtitle file fname. Both times are datetime.timedelta objects.
    Attempts to parse the file first as SRT, then as ASS. Raises IndexError if
    n is out of bounds and ValueError if the file is not valid SRT or ASS.
    """
    with open(fname, encoding="utf_8_sig") as f:
        # Try to read as SRT
        try:
            from srt import SRTParseError, parse

            for line in parse(f, ignore_errors=False):
                if line.index == n:
                    return (line.start, line.end)
            raise IndexError(f"Could not find line {n} in {fname}.")

        except (ImportError, SRTParseError):
            pass
        f.seek(0)
        try:
            from ass import parse

            sub = parse(f)
            # avoid off-by-one error: Aegiusub is 1-indexed
            line = sub.events[n - 1]
            return (line.start, line.end)
        except IndexError:
            raise IndexError(f"Could not find line {n} in {fname}.")
        except (ImportError, ValueError):
            pass
        raise ValueError(f"{fname} is not a supported subtitle file.")


def demux_subs(input_args, sub_index):
    """
    Demuxes the embedded subtitles with index sub_index to a temporary file and
    returns its name. input_args are the ffmpeg arguments up to and including
    the input file. Raises subprocess.CalledProcessError if ffmpeg fails.
    """
    # Naively using filename='{args.input}':si={args.sub_index} in the
    # filtergraph can be extremely slow as this makes ffmpeg demux the entire
    # input file, when we only need a small portion of it.
    (sub_tmp_f, sub_tmp_fname) = mkstemp(suffix=".mkv")
    close(sub_tmp_f)
    demux_cmd = (
        ["ffmpeg"]
        + input_args
        + ["-map", f"0:{sub_index}", "-map", "0:t?", "-c", "copy", "-y", sub_tmp_fname]
    )
    logger.info("Demuxing subtitles")
    try:
        call_ffmpeg(demux_cmd)
    except subprocess.CalledProcessError:
        delete_demuxed_subs(sub_tmp_fname)
        raise
    return sub_tmp_fname


def get_sub_filter(args, input_args):
    """
    Returns a tuple (sub_filter, tmp_fname) of the ffmpeg filter that hardsubs
    as requested by args, and the name of the temporary file it reads, which
    the caller must delete, or None if there is no such file. input_args are
    the ffmpeg arguments up to and including the input file. Raises OSError or
    ValueError if args.sub_file cannot be used and
    subprocess.CalledProcessError if demuxing embedded subtitles fails.
    """
    sub_filter = "copy"
    tmp_fname = None
    if args.sub_file is not None:
        sub_fmt = determine_sub_format(args.sub_file)
        if sub_fmt == SubFormat.SRT:
            sub_filter = f"subtitles={args.sub_file}:force_style='{args.sub_style}'"
        elif sub_fmt == SubFormat.ASS:
            sub_filter = f"ass={args.sub_file}"
    elif args.sub_index is not None:
        tmp_fname = demux_subs(input_args, args.sub_index)
        sub_filter = f"subtitles={tmp_fname}:si=0"
    return (sub_filter, tmp_fname)


def delete_demuxed_subs(fname):
    logger.debug("Deleting demuxed subtitles.")
    try:
        unlink(fname)
    except OSError:
        logger.warning(f"Could not delete demuxed subtitles {fname}")
