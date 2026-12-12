from core.manual_subtitle import generate_whisper_src_srt


def main():
    output_path = generate_whisper_src_srt()
    print(f"Wrote {output_path}")


if __name__ == "__main__":
    main()
