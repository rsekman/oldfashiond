import logging
import sys
from datetime import timedelta
from subprocess import CalledProcessError

from .args import argparser, vf_out
from .encode import SUB_OUT, encoder_for
from .subs import delete_demuxed_subs, get_nth_sub_line, get_sub_filter

logger = logging.getLogger(__name__)


def get_seek_args(args):
    """
    Returns a tuple (start_time, stop_args) of the time to start reading at and
    the ffmpeg arguments for when to stop. Raises OSError, IndexError or
    ValueError if these depend on a subtitle file that cannot be used, see
    get_nth_sub_line.
    """
    if args.ss is not None:
        start_time = args.ss
    elif args.sub_line_start:
        times = get_nth_sub_line(args.sub_file, args.sub_line_start)
        lead_in = timedelta(microseconds=args.sub_lead_in * 1e3)
        start_time = str(times[0] + lead_in)

    if args.to is not None:
        stop_args = ["-to", args.to]
    elif args.t is not None:
        stop_args = ["-t", args.t]
    elif args.sub_line_end:
        times = get_nth_sub_line(args.sub_file, args.sub_line_end)
        stop_args = ["-to", str(times[1])]

    return (start_time, stop_args)


def main():

    args = argparser.parse_args()

    logging.basicConfig(level=args.log_level, format="%(levelname)s: %(message)s")

    if (args.sub_line_start or args.sub_line_end) and not args.sub_file:
        logger.critical(
            "passing --sub-line-start or --sub-line-end requires --sub-file"
        )
        sys.exit(1)

    try:
        encoder = encoder_for(args.output)(args)
    except ValueError as e:
        logger.critical(e)
        sys.exit(1)

    ffmpeg_args = []
    ffmpeg_args += ["-stats"]
    quiet_args = ["-hide_banner", "-loglevel", "warning"]
    if args.quiet:
        ffmpeg_args += quiet_args

    try:
        start_time, stop_args = get_seek_args(args)
    except (OSError, IndexError, ValueError) as e:
        logger.critical(e)
        sys.exit(1)

    ffmpeg_args += ["-ss", start_time, "-copyts"]
    ffmpeg_args += stop_args
    ffmpeg_args += ["-i", args.input]

    # -r needs to be an output argument to not mess up seeking!
    ffmpeg_output_args = ["-r", str(args.rate)]
    # to sync subtitles we have to -copyts and seek twice, see
    # https://trac.ffmpeg.org/wiki/HowToBurnSubtitlesIntoVideo
    ffmpeg_output_args += ["-ss", start_time]

    scale_out = "[scale_out]"
    if args.width > 0:
        scale_filter = f"scale={args.width}:-1:flags=lanczos"
    else:
        scale_filter = "copy"
    scale_filter = f"{vf_out} {scale_filter} {scale_out}"

    if args.sub:
        try:
            sub_filter, sub_tmp_fname = get_sub_filter(args, ffmpeg_args)
        except CalledProcessError:
            logger.critical("Demuxing subtitles failed.")
            sys.exit(1)
        except (OSError, ValueError) as e:
            logger.critical(e)
            sys.exit(1)
    else:
        sub_filter, sub_tmp_fname = ("copy", None)

    user_filters = args.filters
    if not user_filters.endswith(vf_out):
        user_filters += vf_out

    filters = [
        user_filters,
        scale_filter,
        f"{scale_out} {sub_filter} {SUB_OUT}",
    ]
    try:
        encoder.run(ffmpeg_args, ffmpeg_output_args, filters)
    except CalledProcessError as e:
        logger.critical(f"Encoding failed: ffmpeg exited with status {e.returncode}.")
        sys.exit(1)
    finally:
        if sub_tmp_fname is not None:
            delete_demuxed_subs(sub_tmp_fname)
    logger.info("Encode successful.")
