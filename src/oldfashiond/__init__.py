import logging
import sys
from datetime import timedelta
from subprocess import CalledProcessError

from .args import argparser, vf_out
from .encode import SUB_OUT, encoder_for
from .subs import (
    SubFormat,
    delete_demuxed_subs,
    demux_subs,
    determine_sub_format,
    get_nth_sub_line,
)

logger = logging.getLogger(__name__)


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
        if args.ss:
            start_time = args.ss
        elif args.sub_line_start:
            times = get_nth_sub_line(args.sub_file, args.sub_line_start)
            lead_in = timedelta(microseconds=args.sub_lead_in * 1e3)
            start_time = str(times[0] + lead_in)

        ffmpeg_args += ["-ss", start_time, "-copyts"]
        if args.to:
            stop_args = ["-to", args.to]
        elif args.t:
            stop_args = ["-t", args.t]
        elif args.sub_line_end:
            times = get_nth_sub_line(args.sub_file, args.sub_line_end)
            stop_args = ["-to", str(times[1])]
    except (OSError, IndexError, ValueError) as e:
        logger.critical(e)
        sys.exit(1)
    ffmpeg_args += stop_args
    ffmpeg_args += ["-i", args.input]

    # -r needs to be an output argument to not mess up seeking!
    ffmpeg_output_args = ["-r", str(args.rate)]
    if args.sub_file is not None:
        # to sync subtitles we have to -copyts and seek twice, see
        # https://trac.ffmpeg.org/wiki/HowToBurnSubtitlesIntoVideo
        ffmpeg_output_args += ["-ss", start_time]

    scale_out = "[scale_out]"
    if args.width > 0:
        scale_filter = f"scale={args.width}:-1:flags=lanczos"
    else:
        scale_filter = "copy"
    scale_filter = f"{vf_out} {scale_filter} {scale_out}"

    if args.sub_file is not None:
        try:
            sub_fmt = determine_sub_format(args.sub_file)
        except (OSError, ValueError) as e:
            logger.critical(e)
            sys.exit(1)
        if sub_fmt == SubFormat.SRT:
            sub_filter = f"subtitles={args.sub_file}:force_style='{args.sub_style}'"
        elif sub_fmt == SubFormat.ASS:
            sub_filter = f"ass={args.sub_file}"
    elif args.sub_index is not None:
        try:
            sub_tmp_fname = demux_subs(ffmpeg_args, args.sub_index)
        except CalledProcessError:
            logger.critical("Demuxing subtitles failed.")
            sys.exit(1)
        sub_filter = f"subtitles={sub_tmp_fname}:si=0"
    else:
        sub_filter = "copy"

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
        if args.sub_index is not None:
            delete_demuxed_subs(sub_tmp_fname)
    logger.info("Encode successful.")
