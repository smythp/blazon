using System;

namespace Blazon.Source.Codec
{
    /// <summary>
    /// Encode-only entry point. The two constants are fixed v1 limits and are
    /// intentionally public compile-time constants.
    /// </summary>
    public static class JsonCodec
    {
        public const int MaxEncodedBytes = 1048576;
        public const int MaxDepth = 64;

        public static EncodedJson Encode(JsonValue value)
        {
            if (value == null)
            {
                throw CodecErrors.NullArgument("$");
            }

            byte[] destination = new byte[value.EncodedByteCount];
            int cursor = 0;
            WriteFrame[] frames = new WriteFrame[MaxDepth];
            int frameCount = 0;
            JsonValue current = value;

            while (true)
            {
                if (current.Kind == JsonValueKind.Scalar)
                {
                    CopyToken(current.ScalarToken, destination, ref cursor);
                }
                else if (current.Kind == JsonValueKind.Array)
                {
                    JsonValue[] elements = current.Elements;
                    WriteByte((byte)'[', destination, ref cursor);
                    if (elements.Length == 0)
                    {
                        WriteByte((byte)']', destination, ref cursor);
                    }
                    else
                    {
                        PushFrame(frames, ref frameCount, new WriteFrame(current, 1));
                        current = elements[0];
                        continue;
                    }
                }
                else
                {
                    JsonMember[] members = current.Members;
                    WriteByte((byte)'{', destination, ref cursor);
                    if (members.Length == 0)
                    {
                        WriteByte((byte)'}', destination, ref cursor);
                    }
                    else
                    {
                        WriteMemberPrefix(members[0], destination, ref cursor);
                        PushFrame(frames, ref frameCount, new WriteFrame(current, 1));
                        current = members[0].Value;
                        continue;
                    }
                }

                bool descended = false;
                while (frameCount > 0)
                {
                    WriteFrame frame = frames[--frameCount];
                    if (frame.Container.Kind == JsonValueKind.Array)
                    {
                        JsonValue[] elements = frame.Container.Elements;
                        if (frame.NextIndex < elements.Length)
                        {
                            WriteByte((byte)',', destination, ref cursor);
                            current = elements[frame.NextIndex];
                            PushFrame(frames, ref frameCount, new WriteFrame(frame.Container, frame.NextIndex + 1));
                            descended = true;
                            break;
                        }
                        WriteByte((byte)']', destination, ref cursor);
                    }
                    else
                    {
                        JsonMember[] members = frame.Container.Members;
                        if (frame.NextIndex < members.Length)
                        {
                            WriteByte((byte)',', destination, ref cursor);
                            JsonMember member = members[frame.NextIndex];
                            WriteMemberPrefix(member, destination, ref cursor);
                            current = member.Value;
                            PushFrame(frames, ref frameCount, new WriteFrame(frame.Container, frame.NextIndex + 1));
                            descended = true;
                            break;
                        }
                        WriteByte((byte)'}', destination, ref cursor);
                    }
                }
                if (descended)
                {
                    continue;
                }
                break;
            }

            if (cursor != destination.Length)
            {
                throw new InvalidOperationException("Encoded byte count does not match bytes written.");
            }
            return EncodedJson.Create(destination);
        }

        private struct WriteFrame
        {
            internal readonly JsonValue Container;
            internal readonly int NextIndex;

            internal WriteFrame(JsonValue container, int nextIndex)
            {
                Container = container;
                NextIndex = nextIndex;
            }
        }

        private static void PushFrame(WriteFrame[] frames, ref int frameCount, WriteFrame frame)
        {
            if (frameCount >= frames.Length)
            {
                throw new InvalidOperationException("Encoded tree exceeds its validated container depth.");
            }
            frames[frameCount++] = frame;
        }

        private static void WriteMemberPrefix(JsonMember member, byte[] destination, ref int cursor)
        {
            CopyToken(member.KeyToken, destination, ref cursor);
            WriteByte((byte)':', destination, ref cursor);
        }

        private static void CopyToken(byte[] token, byte[] destination, ref int cursor)
        {
            if (token == null || cursor < 0 || token.Length > destination.Length - cursor)
            {
                throw new InvalidOperationException("Cached encoded length is smaller than the bytes to write.");
            }
            Array.Copy(token, 0, destination, cursor, token.Length);
            cursor += token.Length;
        }

        private static void WriteByte(byte value, byte[] destination, ref int cursor)
        {
            if (cursor < 0 || cursor >= destination.Length)
            {
                throw new InvalidOperationException("Cached encoded length is smaller than the bytes to write.");
            }
            destination[cursor++] = value;
        }
    }
}
