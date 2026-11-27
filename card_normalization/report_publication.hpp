#pragma once

#include <array>
#include <cerrno>
#include <filesystem>
#include <fcntl.h>
#include <stdexcept>
#include <system_error>
#include <sys/file.h>
#include <unistd.h>

// All public filenames resolve through one symlink. rename(current) is the
// commit point; a killed writer can leave only the inactive slot incomplete.
namespace reports {
namespace fs = std::filesystem;
inline constexpr std::array names{"cards.jsonl", "missing_first_slice.jsonl", "search_results.jsonl"};

class DirectoryLock {
    int fd_;
public:
    explicit DirectoryLock(const fs::path& dir) : fd_(open(dir.c_str(), O_RDONLY | O_DIRECTORY)) {
        if (fd_ < 0) throw std::system_error(errno, std::generic_category(), dir.string());
        if (flock(fd_, LOCK_EX) != 0) {
            int error = errno;
            close(fd_);
            throw std::system_error(error, std::generic_category(), dir.string());
        }
    }
    ~DirectoryLock() { close(fd_); }
    DirectoryLock(const DirectoryLock&) = delete;
    DirectoryLock& operator=(const DirectoryLock&) = delete;
};

class Publication {
    fs::path output_, state_, active_, next_;
    DirectoryLock lock_;

    static void ensure_directory(const fs::path& path) {
        fs::create_directory(path);
        if (!fs::is_directory(fs::symlink_status(path)))
            throw std::runtime_error("invalid report directory: " + path.string());
    }

    void install_link(const fs::path& target, const fs::path& destination) const {
        auto temp = state_ / "pending-link";
        if (fs::is_symlink(fs::symlink_status(temp))) fs::remove(temp);
        fs::create_symlink(target, temp);
        fs::rename(temp, destination);
    }

    bool check_destination(const fs::path& file) const {
        auto status = fs::symlink_status(file);
        if (!fs::exists(status)) return false;
        bool managed = fs::is_symlink(status) &&
            fs::read_symlink(file) == state_.filename() / "current" / file.filename();
        if (managed && !fs::exists(file)) return true; // interrupted first publication
        if ((!managed && !fs::is_regular_file(status)) || !fs::is_regular_file(file))
            throw std::runtime_error("invalid report destination: " + file.string());
        if (access(file.c_str(), W_OK) != 0)
            throw std::system_error(errno, std::generic_category(), file.string());
        return managed;
    }

public:
    explicit Publication(const fs::path& output)
        : output_(output), state_(output / ".card-reports"), lock_(output) {
        for (auto name : names) check_destination(output_ / name);
        ensure_directory(state_);
        auto current = state_ / "current";
        active_ = fs::is_symlink(current) ? fs::read_symlink(current) : fs::path("a");
        if (active_ != "a" && active_ != "b")
            throw std::runtime_error("invalid report slot: " + current.string());
        next_ = active_ == "a" ? "b" : "a";
        ensure_directory(state_ / active_);
        ensure_directory(state_ / next_);
    }
    fs::path staged(const char* name) const {
        auto path = state_ / next_ / name;
        // Fresh inode, even if a reader still holds a descriptor to an old run.
        auto status = fs::symlink_status(path);
        if (fs::is_regular_file(status)) fs::remove(path);
        else if (fs::exists(status)) throw std::runtime_error("invalid staging file: " + path.string());
        return path;
    }

    void publish() const {
        auto current = state_ / "current";
        if (!fs::is_symlink(current)) install_link(active_, current);
        for (auto name : names) {
            auto file = output_ / name;
            if (check_destination(file)) continue;
            // Migrate existing ordinary files while their old contents remain visible.
            auto previous = state_ / active_ / name;
            if (fs::exists(previous)) fs::remove(previous);
            if (fs::exists(file)) fs::create_hard_link(file, previous);
            install_link(state_.filename() / "current" / name, file);
        }
        install_link(next_, current);
    }
};
} // namespace reports
